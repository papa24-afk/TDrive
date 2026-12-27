"""Sharing through a real relay. Point TDRIVE_TEST_RELAY at `npx wrangler dev` in the relay folder to run it all."""

import io
import json
import os
import time
import zipfile

import httpx
import pytest

from tdrive.db import ROOT_ID
from tdrive.relay import Relay, _Flow, parse_relay, relay_request
from tdrive.share import ShareService
from test_gdrive import make_engine
from test_share import free_port

URL = os.environ.get("TDRIVE_TEST_RELAY", "")
KEY = os.environ.get("TDRIVE_TEST_RELAY_KEY", "")
live = pytest.mark.skipif(not URL, reason="needs a running relay")


def test_reads_what_people_type():
    assert parse_relay("") is None
    r = parse_relay(" my-relay.me.workers.dev/ ", " k ", "http://us%40er:p%3Aw@proxy.test:6060")
    assert r == Relay("my-relay.me.workers.dev", 443, "k", True, ("proxy.test", 6060, "us@er", "p:w"))
    assert r.url == "https://my-relay.me.workers.dev" and "X-Relay-Key: k" in r.headers
    assert parse_relay("http://127.0.0.1:8787").url == "http://127.0.0.1:8787"
    for bad in (("http://my-relay.me.workers.dev",), ("ftp://x.test",), ("a b.test",), ("x.test", "a\r\nHost: b"),
                ("x.test", "", "proxy"), ("x.test:99999",)):
        with pytest.raises(ValueError):
            parse_relay(*bad)


def test_sharing_without_a_relay_says_so(tmp_path):
    eng = make_engine(tmp_path)
    share = ShareService(eng, free_port())
    try:
        folder = eng.db.mkdir(ROOT_ID, "x")
        with pytest.raises(OSError, match="your own free Cloudflare relay"):
            share.create(folder)
        assert share.active_links() == []
    finally:
        share.stop()
        eng.shutdown()


def test_flow_waits_for_the_reader():
    f = _Flow(10)
    assert f.take(10)
    f.give(5)
    assert f.take(5)
    f.cancel()
    assert not f.take(1)
    assert _Flow(0).take(10**9)


@pytest.fixture
def shared(tmp_path):
    eng = make_engine(tmp_path)
    share = ShareService(eng, free_port())
    share.set_relay(URL, KEY)
    top = eng.db.mkdir(ROOT_ID, "Trip <b>")
    sub = eng.db.mkdir(top, "Day 1")
    files = {"a.txt": os.urandom(700_000), "clip.mp4": os.urandom(9_000_000)}
    for (name, data), parent in zip(files.items(), (top, sub)):
        path = tmp_path / name
        path.write_bytes(data)
        job = eng.enqueue_upload(str(path), parent)
        while not job.finished:
            time.sleep(0.02)
    yield eng, share, top, files
    share.stop()
    eng.shutdown()


def visit(url, files, ids):
    with httpx.Client(timeout=60, trust_env=False) as c:
        page = c.get(url)
        assert page.status_code == 200 and "Trip" in page.text and "<b>.zip" not in page.text and "Trip <b>" not in page.text
        for name, data in files.items():
            r = c.get(f"{url}/file/{ids[name]}")
            assert r.content == data and int(r.headers["content-length"]) == len(data)
            r = c.get(f"{url}/file/{ids[name]}", headers={"Range": "bytes=600000-699999"})
            assert r.status_code == 206 and r.content == data[600000:700000]
        r = c.get(f"{url}/zip")
        assert int(r.headers["content-length"]) == len(r.content)
        z = zipfile.ZipFile(io.BytesIO(r.content))
        assert z.testzip() is None
        assert {n.rsplit("/", 1)[-1]: z.read(n) for n in z.namelist() if not n.endswith("/")} == files
        assert c.head(f"{url}/file/{ids['a.txt']}").headers["content-length"] == "700000"
        assert c.get(f"{url}/file/999999").status_code in (404, 410)


@live
def test_links_work_live_and_with_tdrive_closed(shared):
    eng, share, top, files = shared
    link, url = share.create(top, minutes=5)
    assert link.published and url.startswith(URL)
    ids = {"a.txt": eng.db.child_by_name(top, "a.txt").id,
           "clip.mp4": eng.db.resolve_path("/Trip <b>/Day 1/clip.mp4").id}
    visit(url, files, ids)
    assert share.links[link.token].downloads > 0
    share.stop_tunnel()
    time.sleep(0.5)
    visit(url, files, ids)
    share._revoke_cloud(link.token)
    assert httpx.get(url, trust_env=False).status_code == 404


@live
def test_big_and_abandoned_downloads(shared, monkeypatch):
    eng, share, top, files = shared
    monkeypatch.setattr("tdrive.share._CLOUD_MAX_BYTES", 1)
    rec = eng.db.resolve_path("/Trip <b>/Day 1/clip.mp4")
    link, url = share.create(rec.id)
    assert not link.published
    with httpx.stream("GET", url + "/download", trust_env=False) as r:
        next(r.iter_bytes())
    end = time.time() + 15
    while share._relay._flows and time.time() < end:
        time.sleep(0.05)
    assert not share._relay._flows
    assert httpx.get(url + "/download", timeout=60, trust_env=False).content == files["clip.mp4"]


@live
def test_strangers_cannot_use_the_relay(shared):
    _, share, top, _ = shared
    share.create(top)
    with pytest.raises(OSError, match="key is wrong"):
        parse_relay(URL, "nope").check()
    good, bad = parse_relay(URL, KEY), parse_relay(URL, "nope")
    good.check()
    tid = share._tunnel_id
    assert relay_request(bad, "POST", f"/_revoke/{tid}?secret={share._tunnel_secret}&token=x")[0] == 401
    assert relay_request(good, "POST", f"/_revoke/{tid}?secret=not-the-right-secret&token=x")[0] == 403


@live
def test_phone_shares_through_the_relay(tmp_path):
    from test_mobile_bridge import tdrive_mobile as m

    m._state.update({"engine": None, "server": None, "port": 0, "jobs": {}, "links": {}, "tunnel": None,
                     "tunnel_id": "", "tunnel_secret": ""})
    m.init(str(tmp_path / "phone"), "", True)
    e = m._engine()
    try:
        e.run_sync(e.create_vault("phone-relay-pw"))
        e.run_sync(e.open_storage())
        e.transport.latency = 0
        folder = e.db.mkdir(ROOT_ID, "Phone folder")
        with pytest.raises(OSError, match="your own free Cloudflare relay"):
            m.share_link(folder)
        with pytest.raises(OSError, match="key is wrong"):
            m.set_relay(URL, "nope")
        assert json.loads(m.relay_settings())["address"] == ""
        m.set_relay(URL, KEY)
        url = json.loads(m.share_link(folder))["url"]
        assert "Phone folder" in httpx.get(url, trust_env=False).text
        assert json.loads(m.active_shares())["items"][0]["url"] == url
        m._state["tunnel"].close()
        time.sleep(0.5)
        assert "Phone folder" in httpx.get(url, trust_env=False).text
    finally:
        if m._state["tunnel"]:
            m._state["tunnel"].close()
        e.shutdown()
        m._state.update({"tunnel": None, "links": {}})
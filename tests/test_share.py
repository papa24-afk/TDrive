import io
import os
import socket
import time
import zipfile

import httpx
import pytest

from tdrive.config import Settings
from tdrive.db import ROOT_ID
from tdrive.engine import Engine
from tdrive.share import ShareService

CHUNK = 64 * 1024


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def setup(tmp_path):
    eng = Engine(tmp_path, Settings(), demo=True, chunk_size=CHUNK)
    eng.start()
    eng.run_sync(eng.create_vault("pw-for-tests"))
    eng.run_sync(eng.open_storage())
    eng.transport.latency = 0
    src = tmp_path / "Holiday video.mp4"
    payload = os.urandom(CHUNK * 4 + 99)
    src.write_bytes(payload)
    job = eng.enqueue_upload(str(src), ROOT_ID)
    while not job.finished:
        time.sleep(0.02)
    port = free_port()
    share = ShareService(eng, port)
    share._start_tunnel = lambda timeout: f"http://127.0.0.1:{port}"
    rec = eng.db.child_by_name(ROOT_ID, "Holiday video.mp4")
    yield eng, share, rec, payload
    share.stop()
    eng.shutdown()


def test_link_serves_file_and_ranges(setup):
    eng, share, rec, payload = setup
    link, url = share.create(rec.id, minutes=5)
    assert len(link.token) >= 20
    with httpx.Client(timeout=30) as c:
        page = c.get(url)
        assert page.status_code == 200 and "Holiday video.mp4" in page.text and "Download" in page.text
        assert page.headers["cache-control"] == "no-store"
        r = c.get(url + "/download")
        assert r.status_code == 200 and r.content == payload
        assert "attachment" in r.headers["content-disposition"]
        r = c.get(url + "/download", headers={"Range": f"bytes={CHUNK + 10}-"})
        assert r.status_code == 206 and r.content == payload[CHUNK + 10:]
        assert c.get(url.rsplit("/", 1)[0] + "/not-a-token").status_code == 410
    assert link.downloads == 1


def test_link_expires_extends_and_revokes(setup):
    eng, share, rec, payload = setup
    link, url = share.create(rec.id, minutes=1 / 60)
    with httpx.Client(timeout=30) as c:
        assert c.get(url + "/download").status_code == 200
        time.sleep(1.3)
        assert c.get(url).status_code == 410
        assert c.get(url + "/download").status_code == 410
        share.extend(link.token, minutes=5)
        assert c.get(url + "/download").content == payload
        share.revoke(link.token)
        assert c.get(url + "/download").status_code == 410


def test_trashed_file_link_stops_working(setup):
    eng, share, rec, payload = setup
    link, url = share.create(rec.id)
    eng.db.trash(rec.id)
    with httpx.Client(timeout=30) as c:
        assert c.get(url + "/download").status_code == 410


def test_folder_share_and_custom_duration(setup):
    eng, share, rec, payload = setup
    folder_id = eng.db.mkdir(ROOT_ID, "SharedDocs")
    eng.db.move(rec.id, folder_id)
    link, url = share.create(folder_id, minutes=43200)
    assert link.is_dir
    assert link.expires_at - time.time() > 29 * 86400
    with httpx.Client(timeout=30) as c:
        page = c.get(url)
        assert page.status_code == 200 and "SharedDocs" in page.text and "Holiday video.mp4" in page.text
        assert f"Download all (.zip) &middot; {len(payload) / 1024:.1f} KB" in page.text
        r = c.get(f"{url}/file/{rec.id}")
        assert r.status_code == 200 and r.content == payload
        z = c.get(f"{url}/zip")
        assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
            assert zf.namelist() == ["Holiday video.mp4"]
            assert zf.read("Holiday video.mp4") == payload
        z_sel = c.get(f"{url}/zip?ids={rec.id}")
        assert z_sel.status_code == 200
        with zipfile.ZipFile(io.BytesIO(z_sel.content)) as zf:
            assert zf.namelist() == ["Holiday video.mp4"]
        share.set_duration(link.token, 1 / 60)
        time.sleep(1.2)
        assert c.get(url).status_code == 410
        assert c.get(f"{url}/file/{rec.id}").status_code == 410


def test_folder_zip_streams_before_all_files_are_fetched(setup):
    eng, share, rec, payload = setup
    folder_id = eng.db.mkdir(ROOT_ID, "Course 101")
    sub = eng.db.mkdir(folder_id, "Past questions")
    eng.db.move(rec.id, folder_id)
    extra = {}
    for i in range(4):
        data = os.urandom(CHUNK * 2 + i)
        p = eng.base / f"exam {i}.pdf"
        p.write_bytes(data)
        job = eng.enqueue_upload(str(p), sub)
        while not job.finished:
            time.sleep(0.02)
        extra[f"Past questions/exam {i}.pdf"] = data
    link, url = share.create(folder_id, minutes=60)
    eng.transport.latency = 0.25
    eng._cache.clear()
    with httpx.Client(timeout=60) as c:
        started = time.monotonic()
        with c.stream("GET", f"{url}/zip") as z:
            first = time.monotonic() - started
            assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
            announced = int(z.headers["content-length"])
            body = b"".join(z.iter_bytes())
        total = time.monotonic() - started
    assert announced == len(body)
    assert first < total / 2
    with zipfile.ZipFile(io.BytesIO(body)) as zf:
        assert zf.testzip() is None
        assert sorted(zf.namelist()) == sorted(["Holiday video.mp4", *extra])
        assert zf.read("Holiday video.mp4") == payload
        for name, data in extra.items():
            assert zf.read(name) == data

def test_zip_opens_in_windows_and_names_keep_unicode(setup, tmp_path):
    eng, share, rec, payload = setup
    folder_id = eng.db.mkdir(ROOT_ID, "Résumé docs")
    eng.db.move(rec.id, folder_id)
    p = tmp_path / "empty.txt"
    p.write_bytes(b"")
    job = eng.enqueue_upload(str(p), eng.db.mkdir(folder_id, "Ünïcode"))
    while not job.finished:
        time.sleep(0.02)
    link, url = share.create(folder_id, minutes=60)
    with httpx.Client(timeout=60) as c:
        z = c.get(f"{url}/zip")
    assert int(z.headers["content-length"]) == len(z.content)
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        assert zf.testzip() is None
        assert sorted(zf.namelist()) == ["Holiday video.mp4", "Ünïcode/empty.txt"]
        assert zf.read("Holiday video.mp4") == payload
    if os.name == "nt":
        import subprocess
        out = tmp_path / "out.zip"
        out.write_bytes(z.content)
        dest = tmp_path / "unzipped"
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Expand-Archive -LiteralPath '{out}' -DestinationPath '{dest}'"], check=True)
        assert (dest / "Holiday video.mp4").read_bytes() == payload
        assert (dest / "Ünïcode" / "empty.txt").read_bytes() == b""
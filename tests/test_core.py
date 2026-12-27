import hashlib
import os
import socket
import time
from pathlib import Path

import httpx
import pytest

from tdrive.config import Settings, Target
from tdrive.crypto import WrongPassword
from tdrive.db import ROOT_ID
from tdrive.engine import Engine
from tdrive.webdav import WebDAVServer, parse_range

CHUNK = 64 * 1024


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def engine(tmp_path):
    settings = Settings(upload_workers=3, download_workers=3, cache_chunks=2)
    eng = Engine(tmp_path, settings, demo=True, chunk_size=CHUNK)
    eng.start()
    eng.run_sync(eng.create_vault("correct horse"))
    eng.run_sync(eng.open_storage())
    eng.transport.latency = 0
    eng.run_sync(eng.set_targets([Target(0), Target(-1001), Target(-1002)]))
    yield eng
    eng.shutdown()


def wait_job(eng, job, timeout=20):
    deadline = time.time() + timeout
    while not job.finished and time.time() < deadline:
        time.sleep(0.02)
    assert job.state == "done", job.error


def test_vault_password(tmp_path):
    eng = Engine(tmp_path, Settings(), demo=True)
    eng.start()
    eng.run_sync(eng.create_vault("pw1"))
    eng.run_sync(eng.unlock("pw1"))
    with pytest.raises(WrongPassword):
        eng.run_sync(eng.unlock("nope"))
    eng.shutdown()


def test_upload_roundtrip_and_rotation(engine, tmp_path):
    src = tmp_path / "data.bin"
    payload = os.urandom(CHUNK * 7 + 123)
    src.write_bytes(payload)
    job = engine.enqueue_upload(str(src), ROOT_ID)
    wait_job(engine, job)
    rec = engine.db.child_by_name(ROOT_ID, "data.bin")
    assert rec.size == len(payload)
    assert rec.sha256 == hashlib.sha256(payload).hexdigest()
    chunks = engine.db.chunks(rec.id)
    assert len(chunks) == 8
    assert {c.channel_id for c in chunks} == {0, -1001, -1002}
    blob_dir = tmp_path / "blobs"
    stored = b"".join(p.read_bytes() for p in blob_dir.rglob("*.bin"))
    assert payload[:4096] not in stored
    out = tmp_path / "out.bin"
    job = engine.enqueue_download(rec.id, str(out))
    wait_job(engine, job)
    assert out.read_bytes() == payload


def test_trash_restore_purge(engine, tmp_path):
    folder = engine.db.mkdir(ROOT_ID, "Docs")
    src = tmp_path / "a.txt"
    src.write_bytes(b"x" * (CHUNK + 10))
    wait_job(engine, engine.enqueue_upload(str(src), folder))
    engine.db.trash(folder)
    assert engine.db.children(ROOT_ID) == []
    assert [r.name for r in engine.db.list_trash()] == ["Docs"]
    engine.db.restore(folder)
    assert [r.name for r in engine.db.children(folder)] == ["a.txt"]
    engine.db.trash(folder)
    engine.run_sync(engine.empty_trash())
    assert engine.db.pending_deletes() == []
    assert not [p for p in (tmp_path / "blobs").rglob("*.bin") if p.parent.name not in ("-1", "-2")]


def test_categories_span_folders(engine, tmp_path):
    folder = engine.db.mkdir(ROOT_ID, "Trip")
    for name, parent in (("a.JPG", ROOT_ID), ("b.png", folder), ("clip.mp4", folder), ("song.mp3", ROOT_ID),
                         ("notes.pdf", folder), ("setup.apk", ROOT_ID), ("data.bin", ROOT_ID)):
        p = tmp_path / name
        p.write_bytes(b"x" * 1000)
        wait_job(engine, engine.enqueue_upload(str(p), parent))
    assert sorted(r.name for r in engine.db.list_category("photos")) == ["a.JPG", "b.png"]
    assert [r.name for r in engine.db.list_category("videos")] == ["clip.mp4"]
    assert [r.name for r in engine.db.list_category("archives")] == ["setup.apk"]
    usage = engine.db.category_usage()
    assert usage["photos"] == (2, 2000) and usage["documents"] == (1, 1000) and "other" not in usage
    engine.db.trash(folder)
    assert [r.name for r in engine.db.list_category("photos")] == ["a.JPG"]


def test_parse_range():
    assert parse_range("bytes=0-9", 100) == (0, 9)
    assert parse_range("bytes=50-", 100) == (50, 99)
    assert parse_range("bytes=-10", 100) == (90, 99)
    assert parse_range("bytes=90-500", 100) == (90, 99)
    assert parse_range(None, 100) is None
    with pytest.raises(ValueError):
        parse_range("bytes=100-", 100)


def test_webdav_end_to_end(engine):
    port = free_port()
    server = WebDAVServer(engine, "127.0.0.1", port)
    assert server.start(), server.error
    base = f"http://127.0.0.1:{port}"
    payload = os.urandom(CHUNK * 5 + 777)
    try:
        with httpx.Client(timeout=30) as c:
            assert c.request("MKCOL", f"{base}/Videos").status_code == 201
            assert c.put(f"{base}/Videos/movie%20one.mp4", content=payload).status_code == 201
            r = c.request("PROPFIND", f"{base}/Videos", headers={"Depth": "1"})
            assert r.status_code == 207 and "movie%20one.mp4" in r.text
            r = c.get(f"{base}/Videos/movie%20one.mp4")
            assert r.content == payload
            start = CHUNK * 2 - 100
            r = c.get(f"{base}/Videos/movie%20one.mp4", headers={"Range": f"bytes={start}-"})
            assert r.status_code == 206
            assert r.headers["content-range"] == f"bytes {start}-{len(payload) - 1}/{len(payload)}"
            assert r.content == payload[start:]
            r = c.get(f"{base}/Videos/movie%20one.mp4", headers={"Range": "bytes=10-20"})
            assert r.content == payload[10:21]
            assert c.put(f"{base}/Videos/movie%20one.mp4", content=b"new").status_code == 204
            assert c.get(f"{base}/Videos/movie%20one.mp4").content == b"new"
            r = c.request("MOVE", f"{base}/Videos/movie%20one.mp4",
                          headers={"Destination": f"{base}/renamed.mp4"})
            assert r.status_code == 201
            assert c.request("COPY", f"{base}/renamed.mp4",
                             headers={"Destination": f"{base}/copy.mp4"}).status_code == 201
            assert c.get(f"{base}/copy.mp4").content == b"new"
            assert c.delete(f"{base}/renamed.mp4").status_code == 204
            assert c.get(f"{base}/renamed.mp4").status_code == 404
            assert c.get(f"{base}/copy.mp4").content == b"new"
            assert c.get(f"{base}/copy.mp4", headers={"Host": "evil.example"}).status_code == 403
            assert c.request("OPTIONS", f"{base}/").headers["dav"] == "1, 2"
    finally:
        server.stop()


def test_pieces_are_captioned_and_check_finds_deleted(engine, tmp_path):
    seen = []
    original = engine.transport.upload

    async def spy(channel_id, data, name, progress=None, on_wait=None, caption=""):
        seen.append((name, caption))
        return await original(channel_id, data, name, progress, on_wait, caption)
    engine.transport.upload = spy
    for n in ("keep.bin", "lose.bin"):
        p = tmp_path / n
        p.write_bytes(os.urandom(CHUNK * 2 + 5))
        wait_job(engine, engine.enqueue_upload(str(p), ROOT_ID))
    assert seen and all(name.startswith("TDrive-data-") and "Do not delete" in cap for name, cap in seen)
    result = engine.run_sync(engine.check_files())
    assert result["checked"] == 2 and result["broken"] == []
    lose = engine.db.child_by_name(ROOT_ID, "lose.bin")
    victim = engine.db.chunks(lose.id)[1]
    os.remove(tmp_path / "blobs" / str(victim.channel_id) / f"{victim.message_id}.bin")
    result = engine.run_sync(engine.check_files())
    assert result["broken"] == ["lose.bin"] and result["missing"] == 1
    assert engine.db.child_by_name(ROOT_ID, "lose.bin").broken
    assert not engine.db.child_by_name(ROOT_ID, "keep.bin").broken
    engine.db.set_check_results(set())
    job = engine.enqueue_download(lose.id, str(tmp_path / "out.bin"))
    deadline = time.time() + 20
    while not job.finished and time.time() < deadline:
        time.sleep(0.02)
    assert job.state == "failed"
    assert engine.db.child_by_name(ROOT_ID, "lose.bin").broken


def test_index_backup_restore(engine, tmp_path):
    engine.db.mkdir(ROOT_ID, "Keep")
    engine.run_sync(engine.backup_index())
    with pytest.raises(WrongPassword):
        engine.run_sync(engine.restore_index("wrong"))
    assert engine.run_sync(engine.restore_index("correct horse")) is False
    assert (tmp_path / "index.db.restored").exists()

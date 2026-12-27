import errno
import json
import os
import time

import pytest

from tdrive.config import Settings
from tdrive.db import ROOT_ID
from tdrive.drive import TDriveFS
from tdrive.engine import Engine

CHUNK = 64 * 1024


@pytest.fixture()
def fs(tmp_path):
    eng = Engine(tmp_path, Settings(upload_workers=2, download_workers=2, cache_chunks=3), demo=True,
                 chunk_size=CHUNK)
    eng.start()
    eng.run_sync(eng.create_vault("pw-for-tests"))
    eng.run_sync(eng.open_storage())
    eng.transport.latency = 0.05
    yield TDriveFS(eng, tmp_path / "staging", 1 << 40)
    eng.shutdown()


def settle(fs, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        jobs_busy = any(not j.finished for j in fs.engine.jobs.values())
        if fs.busy() == 0 and not jobs_busy:
            return
        time.sleep(0.05)
    raise AssertionError("drive did not settle")


def write_file(fs, path, data, piece=10_000):
    fh = fs.create(path, 0o666)
    for off in range(0, len(data), piece):
        fs.write(path, data[off:off + piece], off, fh)
    fs.release(path, fh)


def read_all(fs, path, piece=7_000):
    size = fs.getattr(path)["st_size"]
    out = b""
    fh = fs.open(path, os.O_RDONLY)
    while len(out) < size:
        out += fs.read(path, piece, len(out), fh)
    fs.release(path, fh)
    return out


def test_copy_in_then_read_back(fs):
    data = os.urandom(CHUNK * 3 + 500)
    fs.mkdir("/Videos", 0o777)
    write_file(fs, "/Videos/clip.mp4", data)
    assert any(e[0] == "clip.mp4" for e in fs.readdir("/Videos", 0)[2:])
    assert fs.getattr("/Videos/clip.mp4")["st_size"] == len(data)
    settle(fs)
    rec = fs.db.resolve_path("/Videos/clip.mp4")
    assert rec.size == len(data) and len(fs.db.chunks(rec.id)) == 4
    assert not fs.staged and not list(fs.staging.iterdir())
    assert read_all(fs, "/Videos/clip.mp4") == data
    assert fs.read("/Videos/clip.mp4", 1000, CHUNK - 300, 0) == data[CHUNK - 300:CHUNK + 700]


def test_office_lock_and_temp_files_stay_local(fs):
    write_file(fs, "/report.docx", b"v1" * 1000)
    settle(fs)
    write_file(fs, "/~$report.docx", b"owner")
    assert fs.read("/~$report.docx", 100, 0, 0) == b"owner"
    write_file(fs, "/~WRD0001.tmp", b"v2" * 1000)
    settle(fs)
    names = {c.name for c in fs.db.children(ROOT_ID)}
    assert "~$report.docx" not in names and "~WRD0001.tmp" not in names
    fs.rename("/report.docx", "/~WRL0001.tmp")
    fs.rename("/~WRD0001.tmp", "/report.docx")
    fs.unlink("/~WRL0001.tmp")
    fs.unlink("/~$report.docx")
    settle(fs)
    names = {c.name for c in fs.db.children(ROOT_ID)}
    assert names == {"report.docx"}
    assert read_all(fs, "/report.docx") == b"v2" * 1000
    assert not fs.staged and not list(fs.staging.iterdir())


def test_leftover_lock_file_is_dropped_on_restart(fs):
    write_file(fs, "/~$notes.docx", b"owner")
    fs.staged.clear()
    assert fs.recover() == 0
    assert not list(fs.staging.iterdir())


def test_edit_existing_file_in_place(fs):
    data = os.urandom(CHUNK * 2)
    write_file(fs, "/doc.bin", data)
    settle(fs)
    fh = fs.open("/doc.bin", os.O_RDWR)
    fs.write("/doc.bin", b"HELLO", CHUNK + 10, fh)
    fs.release("/doc.bin", fh)
    settle(fs)
    expected = data[:CHUNK + 10] + b"HELLO" + data[CHUNK + 15:]
    assert read_all(fs, "/doc.bin") == expected
    assert len([c for c in fs.db.children(ROOT_ID) if c.name == "doc.bin"]) == 1


def test_rename_while_uploading_and_delete(fs):
    write_file(fs, "/tmp.txt", b"x" * (CHUNK * 4))
    fs.mkdir("/Docs", 0o777)
    fs.rename("/tmp.txt", "/Docs/final.txt")
    assert fs.getattr("/Docs/final.txt")["st_size"] == CHUNK * 4
    with pytest.raises(OSError) as e:
        fs.getattr("/tmp.txt")
    assert e.value.errno == errno.ENOENT
    settle(fs)
    assert fs.db.resolve_path("/Docs/final.txt").size == CHUNK * 4
    assert fs.db.resolve_path("/tmp.txt") is None
    with pytest.raises(OSError) as e:
        fs.rmdir("/Docs")
    assert e.value.errno == errno.ENOTEMPTY
    fs.unlink("/Docs/final.txt")
    fs.rmdir("/Docs")
    assert [r.name for r in fs.db.list_trash()] == ["final.txt", "Docs"] or len(fs.db.list_trash()) == 2


def test_truncate_overwrite_and_empty_file(fs):
    write_file(fs, "/a.txt", b"old contents")
    settle(fs)
    fh = fs.open("/a.txt", os.O_WRONLY)
    fs.truncate("/a.txt", 0, fh)
    fs.write("/a.txt", b"new", 0, fh)
    fs.release("/a.txt", fh)
    fh = fs.create("/empty.txt", 0o666)
    fs.release("/empty.txt", fh)
    settle(fs)
    assert read_all(fs, "/a.txt") == b"new"
    assert fs.db.resolve_path("/empty.txt").size == 0


def test_recover_unfinished_upload(fs):
    fs.staging.mkdir(exist_ok=True)
    (fs.staging / "abc.bin").write_bytes(b"survived a crash")
    (fs.staging / "abc.json").write_text(json.dumps({"path": "/recovered.txt"}))
    assert fs.recover() == 1
    settle(fs)
    assert read_all(fs, "/recovered.txt") == b"survived a crash"


def test_ignored_and_statfs(fs):
    with pytest.raises(OSError):
        fs.create("/desktop.ini", 0o666)
    st = fs.statfs("/")
    assert st["f_blocks"] > 0 and st["f_bavail"] <= st["f_blocks"]

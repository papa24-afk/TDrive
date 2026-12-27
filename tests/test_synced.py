import os
import sys

import pytest

from tdrive import synced
from tdrive.gdrive import GoogleError, GoogleMove, picked
from tdrive.synced import SyncedFolder
from test_gdrive import CHUNK, make_engine, read_all

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Sync folders are a Windows feature")


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    base = tmp_path / "OneDrive"
    (base / "School" / "Week 1").mkdir(parents=True)
    files = {"loose.txt": b"loose file", "empty.txt": b"", "School/notes.pdf": os.urandom(CHUNK * 2 + 3),
             "School/Week 1/slides.pdf": os.urandom(900)}
    for rel, data in files.items():
        (base / rel).write_bytes(data)
    hidden = base / "desktop.ini"
    hidden.write_bytes(b"x")
    os.system(f'attrib +h +s "{hidden}"')
    removed = []

    def fake_recycle(path):
        removed.append(os.path.relpath(path, base).replace("\\", "/"))
        os.remove(path)
    monkeypatch.setattr(synced, "recycle", fake_recycle)
    return base, files, removed


def move(eng, drive, remove=True, names=None):
    async def go():
        sources, files = [("root", "")], []
        if names:
            sources, files = picked([{"meta": m, "state": "all"} for m in await drive.children("root")
                                     if m["name"] in names])
        return await GoogleMove(eng, drive, sources, remove, files=files).run()
    return eng.run_sync(go(), timeout=60)


def test_moves_everything_and_removes_only_after_storing(tmp_path, cloud):
    base, files, removed = cloud
    eng = make_engine(tmp_path)
    try:
        drive = SyncedFolder("onedrive", base)
        assert eng.run_sync(drive.usage()) == (4, sum(map(len, files.values())))
        done = move(eng, drive)
        assert done["phase"] == "done" and not done["failed"] and done["files_done"] == 4, done
        assert sorted(removed) == sorted(files) and done["freed"] == sum(map(len, files.values()))
        for rel, data in files.items():
            assert read_all(eng, eng.db.resolve_path(f"/OneDrive/{rel}")) == data
        assert (base / "desktop.ini").exists()
    finally:
        eng.shutdown()


def test_picked_items_only_and_copy_keeps_the_originals(tmp_path, cloud):
    base, files, removed = cloud
    eng = make_engine(tmp_path)
    try:
        drive = SyncedFolder("icloud", base)
        assert move(eng, drive, remove=False, names=["loose.txt"])["files_done"] == 1
        rec = eng.db.resolve_path("/iCloud/loose.txt")
        assert not rec.is_dir and read_all(eng, rec) == files["loose.txt"] and not removed
        assert move(eng, drive, remove=False, names=["loose.txt"])["files_total"] == 0
        eng.db.trash(rec.id)
        assert move(eng, drive, names=["loose.txt"])["files_done"] == 1
        assert removed == ["loose.txt"]
        assert read_all(eng, eng.db.resolve_path("/iCloud/loose.txt")) == files["loose.txt"]
        (base / "loose.txt").write_bytes(b"a newer file with the old name")
        assert move(eng, drive, names=["loose.txt"])["files_done"] == 1
        assert read_all(eng, eng.db.resolve_path("/iCloud/loose (1).txt")) == b"a newer file with the old name"
        assert eng.db.resolve_path("/iCloud/School") is None and (base / "School/notes.pdf").exists()
    finally:
        eng.shutdown()


def test_original_stays_when_storing_fails_or_the_file_changes(tmp_path, cloud, monkeypatch):
    base, files, removed = cloud
    eng = make_engine(tmp_path)
    try:
        drive = SyncedFolder("onedrive", base)
        store = eng.store_stream

        async def broken(parent, name, *a, **kw):
            if name == "notes.pdf":
                raise ConnectionError("Telegram went away")
            rec = await store(parent, name, *a, **kw)
            if name == "slides.pdf":
                (base / "School/Week 1/slides.pdf").write_bytes(b"edited just after the copy")
            return rec
        monkeypatch.setattr(eng, "store_stream", broken)
        done = move(eng, drive)
        assert sorted(removed) == ["empty.txt", "loose.txt"]
        assert {os.path.basename(f["name"]) for f in done["failed"]} == {"notes.pdf", "slides.pdf"}
        assert (base / "School/notes.pdf").read_bytes() == files["School/notes.pdf"]
        assert (base / "School/Week 1/slides.pdf").read_bytes() == b"edited just after the copy"
    finally:
        eng.shutdown()


def test_never_leaves_the_folder(tmp_path):
    base = tmp_path / "OneDrive"
    base.mkdir()
    drive = SyncedFolder("onedrive", base)
    with pytest.raises(GoogleError):
        drive._path("onedrive:..\\secret.txt|1|1")
    with pytest.raises(GoogleError):
        SyncedFolder("onedrive", base.anchor)


def test_recycle_sends_to_the_recycle_bin(tmp_path):
    f = tmp_path / "TDrive recycle check, safe to delete.txt"
    f.write_bytes(b"x")
    synced.recycle(str(f))
    assert not f.exists()
    with pytest.raises(GoogleError):
        synced.recycle(str(tmp_path / "missing.txt"))
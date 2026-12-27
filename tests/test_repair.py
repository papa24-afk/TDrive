import sqlite3

from tdrive.db import ROOT_ID, Database


def test_damaged_indexes_are_rebuilt_on_open(tmp_path):
    path = tmp_path / "index.db"
    db = Database(path)
    folder = db.mkdir(ROOT_ID, "Docs")
    fid = db.create_pending_file(folder, "a.txt", "text/plain")
    db.add_chunk(fid, 0, 42, b"n" * 12, -1, 10)
    db.conn().close()

    raw = sqlite3.connect(str(path))
    raw.execute("PRAGMA writable_schema=ON")
    root = raw.execute("SELECT rootpage FROM sqlite_master WHERE name='ix_files_parent'").fetchone()[0]
    page_size = raw.execute("PRAGMA page_size").fetchone()[0]
    raw.close()
    with open(path, "r+b") as f:
        f.seek((root - 1) * page_size)
        f.write(b"\xff" * page_size)
    check = sqlite3.connect(str(path))
    assert check.execute("PRAGMA quick_check").fetchone()[0] != "ok"
    check.close()

    repaired = Database(path)
    assert repaired.healthy()
    assert [r.name for r in repaired.children(ROOT_ID)] == ["Docs"]
    assert [c.message_id for c in repaired.chunks(fid)] == [42]
    assert list(tmp_path.glob("index.db.damaged-*"))

import os
import shutil
import time

from tdrive.config import Settings
from tdrive.db import ROOT_ID
from tdrive.engine import Engine

CHUNK = 64 * 1024


def wait(job, timeout=30):
    deadline = time.time() + timeout
    while not job.finished and time.time() < deadline:
        time.sleep(0.02)
    assert job.state == "done", job.error


def read_all(eng, rec):
    async def collect():
        out = bytearray()
        async for piece in eng.iter_range(rec, 0, rec.size - 1):
            out += piece
        return bytes(out)
    return eng.run_sync(collect())


def test_files_added_on_phone_reach_the_pc_and_survive_phone_refresh(tmp_path):
    pc_dir, phone_dir = tmp_path / "pc", tmp_path / "phone"
    pc_dir.mkdir()
    pc = Engine(pc_dir, Settings(), demo=True, chunk_size=CHUNK)
    pc.start()
    pc.run_sync(pc.create_vault("journal-pw"))
    pc.run_sync(pc.open_storage())
    pc.transport.latency = 0
    pc.db.mkdir(ROOT_ID, "Docs")
    pc.run_sync(pc.backup_index())

    shutil.copytree(pc_dir / "blobs", phone_dir / "blobs")
    phone = Engine(phone_dir, Settings(), demo=True, chunk_size=CHUNK, read_only=True)
    phone.start()
    assert phone.run_sync(phone.restore_index("journal-pw"))
    phone.run_sync(phone.open_storage())
    phone.transport.latency = 0

    camera = phone.db.mkdirs("/Phone backup/Camera")
    payload = os.urandom(CHUNK * 2 + 5)
    src = tmp_path / "IMG_1.jpg"
    src.write_bytes(payload)
    job = phone.enqueue_upload(str(src), camera)
    wait(job)
    phone.db.set_thumbnail(job.pending_file_id, b"thumb")
    assert phone.run_sync(phone.send_journal([camera, job.pending_file_id])) == 2

    shutil.copytree(phone_dir / "blobs", pc_dir / "blobs", dirs_exist_ok=True)
    assert pc.run_sync(pc.import_journal()) == 2
    rec = pc.db.resolve_path("/Phone backup/Camera/IMG_1.jpg")
    assert rec is not None and rec.size == len(payload)
    assert read_all(pc, rec) == payload
    assert pc.db.thumbnail(rec.id) == b"thumb"
    assert pc.run_sync(pc.import_journal()) == 0

    docs = phone.db.resolve_path("/Docs").id
    phone.db.mark_seen([])
    phone.run_sync(phone.send_journal([docs, job.pending_file_id]))
    phone.db.conn().execute("DELETE FROM journal_seen")
    entries = phone.db.export_entries([docs, job.pending_file_id], "again")
    phone.run_sync(phone.transport.send_journal(
        *(lambda n, ct: (n + ct, "#tdrive-added v1"))(*phone.cipher.encrypt(
            __import__("json").dumps({"v": 1, "entries": entries}).encode(), b"tdrive-journal"))))
    shutil.copytree(phone_dir / "blobs", pc_dir / "blobs", dirs_exist_ok=True)
    assert pc.run_sync(pc.import_journal()) == 0
    assert len(pc.db.children(pc.db.resolve_path("/Phone backup/Camera").id)) == 1

    time.sleep(1.1)
    pc.db.mkdir(ROOT_ID, "Older backup")
    pc.run_sync(pc.backup_index())
    pc_has_it = pc.db.resolve_path("/Phone backup/Camera/IMG_1.jpg")
    assert pc_has_it is not None
    shutil.copytree(pc_dir / "blobs", phone_dir / "blobs", dirs_exist_ok=True)
    assert phone.run_sync(phone.refresh_index())
    phone.run_sync(phone.import_journal())
    assert len([r for r in phone.db.children(phone.db.resolve_path("/Phone backup/Camera").id)]) == 1
    assert phone.db.resolve_path("/Older backup") is not None
    assert not phone.run_sync(phone.refresh_index())

    phone.shutdown()
    pc.shutdown()


def test_files_added_on_one_pc_survive_an_older_backup_from_another_pc(tmp_path):
    main_dir, other_dir, phone_dir = tmp_path / "main", tmp_path / "other", tmp_path / "phone"
    main_dir.mkdir()
    main = Engine(main_dir, Settings(), demo=True, chunk_size=CHUNK)
    main.start()
    main.run_sync(main.create_vault("two-pcs"))
    main.run_sync(main.open_storage())
    main.transport.latency = 0
    main.db.mkdir(ROOT_ID, "Old stuff")
    main.run_sync(main.backup_index())

    shutil.copytree(main_dir / "blobs", other_dir / "blobs")
    other = Engine(other_dir, Settings(), demo=True, chunk_size=CHUNK)
    other.start()
    assert other.run_sync(other.restore_index("two-pcs"))
    other.run_sync(other.open_storage())
    other.transport.latency = 0

    imported = main.db.mkdirs("/Google Drive/Course 101")
    payload = os.urandom(CHUNK + 7)
    src = tmp_path / "notes.pdf"
    src.write_bytes(payload)
    wait(main.enqueue_upload(str(src), imported))
    main.run_sync(main.backup_index())
    while main.run_sync(main.announce_new()):
        pass
    assert main.db.unannounced(main.device_id()) == []

    time.sleep(1.1)
    other.db.mkdir(ROOT_ID, "Made on the other PC")
    other.run_sync(other.backup_index())
    for d in (main_dir, other_dir):
        shutil.copytree(d / "blobs", phone_dir / "blobs", dirs_exist_ok=True)
    shutil.copytree(main_dir / "blobs", other_dir / "blobs", dirs_exist_ok=True)

    phone = Engine(phone_dir, Settings(), demo=True, chunk_size=CHUNK, read_only=True)
    phone.start()
    assert phone.run_sync(phone.restore_index("two-pcs"))
    phone.run_sync(phone.open_storage())
    phone.transport.latency = 0
    assert phone.db.resolve_path("/Made on the other PC") is not None
    assert phone.db.resolve_path("/Google Drive/Course 101/notes.pdf") is None
    phone.run_sync(phone.import_journal())
    rec = phone.db.resolve_path("/Google Drive/Course 101/notes.pdf")
    assert rec is not None and read_all(phone, rec) == payload

    assert other.run_sync(other.import_journal()) >= 1
    assert other.db.resolve_path("/Google Drive/Course 101/notes.pdf") is not None
    assert other.run_sync(other.announce_new()) >= 0
    before = len(main.db.children(imported))
    main.run_sync(main.import_journal())
    assert len(main.db.children(imported)) == before
    assert main.run_sync(main.announce_new()) <= 1

    phone.shutdown()
    other.shutdown()
    main.shutdown()

def test_refresh_keeps_going_past_a_bad_note_and_a_name_clash(tmp_path):
    import json

    main_dir, other_dir = tmp_path / "main", tmp_path / "other"
    main_dir.mkdir()
    main = Engine(main_dir, Settings(), demo=True, chunk_size=CHUNK)
    main.start()
    main.run_sync(main.create_vault("refresh-pw"))
    main.run_sync(main.open_storage())
    main.transport.latency = 0
    main.db.mkdir(ROOT_ID, "Docs")
    main.run_sync(main.backup_index())
    shutil.copytree(main_dir / "blobs", other_dir / "blobs")
    other = Engine(other_dir, Settings(), demo=True, chunk_size=CHUNK)
    other.start()
    assert other.run_sync(other.restore_index("refresh-pw"))
    other.run_sync(other.open_storage())
    other.transport.latency = 0

    with other.db.tx() as c:
        c.execute("INSERT INTO files(parent_id, name, size, is_dir, created_at, modified_at, status) "
                  "VALUES (?, 'Lectures', 0, 0, 0, 0, 'ready')", (ROOT_ID,))

    folder = main.db.mkdirs("/Lectures/Week 1")
    payload = os.urandom(CHUNK + 5)
    src = tmp_path / "slides.pdf"
    src.write_bytes(payload)
    wait(main.enqueue_upload(str(src), folder))
    while main.run_sync(main.announce_new()):
        pass
    main.run_sync(main.transport.send_journal(b"\x00" * 64, "#tdrive-added v1 n=1"))
    broken = {"uid": "bad-1", "folder": "/", "name": "bad/name", "dir": False, "size": 1, "chunks": [[0, 999999, "00", -1, 1]]}
    nonce, ct = main.cipher.encrypt(json.dumps({"v": 1, "entries": [broken]}).encode(), b"tdrive-journal")
    main.run_sync(main.transport.send_journal(nonce + ct, "#tdrive-added v1 n=1"))
    late = tmp_path / "late.txt"
    late.write_bytes(b"uploaded after the bad notes")
    wait(main.enqueue_upload(str(late), ROOT_ID))
    main.run_sync(main.announce_new())

    shutil.copytree(main_dir / "blobs", other_dir / "blobs", dirs_exist_ok=True)
    assert other.run_sync(other.import_journal()) >= 2
    assert other.journal_skipped == 1
    assert other.db.resolve_path("/Lectures").is_dir is False
    rec = other.db.resolve_path("/Lectures (folder)/Week 1/slides.pdf")
    assert rec is not None and read_all(other, rec) == payload
    assert read_all(other, other.db.resolve_path("/late.txt")) == b"uploaded after the bad notes"
    assert other.run_sync(other.import_journal()) == 0 and other.journal_skipped == 0

    other.shutdown()
    main.shutdown()
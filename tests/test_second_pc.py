import os
import shutil
import time

from tdrive.config import Settings
from tdrive.db import ROOT_ID
from tdrive.engine import BACKUP_TAG, Engine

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


def test_second_pc_that_started_an_empty_drive_can_load_the_real_files(tmp_path):
    pc_dir, other_dir = tmp_path / "pc", tmp_path / "other"
    pc_dir.mkdir()
    other_dir.mkdir()
    pc = Engine(pc_dir, Settings(), demo=True, chunk_size=CHUNK)
    pc.start()
    pc.run_sync(pc.create_vault("same-password"))
    pc.run_sync(pc.open_storage())
    pc.transport.latency = 0
    folder = pc.db.mkdir(ROOT_ID, "Movies")
    payload = os.urandom(CHUNK * 2 + 99)
    src = tmp_path / "film.mp4"
    src.write_bytes(payload)
    wait(pc.enqueue_upload(str(src), folder))
    pc.run_sync(pc.backup_index())
    pc.shutdown()
    shutil.copytree(pc_dir / "blobs", other_dir / "blobs")

    other = Engine(other_dir, Settings(), demo=True, chunk_size=CHUNK)
    other.start()
    assert other.run_sync(other.find_backup()) is True
    other.run_sync(other.create_vault("same-password"))
    other.run_sync(other.open_storage())
    other.transport.latency = 0
    before = len(other.run_sync(other.transport.backup_captions(BACKUP_TAG)) or [])
    other.run_sync(other.backup_index())
    assert len(other.run_sync(other.transport.backup_captions(BACKUP_TAG)) or []) == before

    other.db.set_meta("had_files", "1")
    other.run_sync(other.backup_index())
    assert other.run_sync(other.restore_index("same-password")) is False
    other.shutdown()
    restarted = tmp_path / "restarted"
    shutil.copytree(other_dir, restarted)

    again = Engine(restarted, Settings(), demo=True, chunk_size=CHUNK)
    again.start()
    again.run_sync(again.unlock("same-password"))
    again.run_sync(again.open_storage())
    again.transport.latency = 0
    rec = again.db.resolve_path("/Movies/film.mp4")
    assert rec is not None
    assert read_all(again, rec) == payload
    again.shutdown()

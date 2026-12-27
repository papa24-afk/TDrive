import os
import time

from tdrive.config import Settings
from tdrive.db import ROOT_ID
from tdrive.engine import Engine

CHUNK = 64 * 1024
PIECES = 12


def open_engine(base, latency=0.0):
    eng = Engine(base, Settings(upload_workers=2, download_workers=2), demo=True, chunk_size=CHUNK)
    eng.start()
    if eng.vault.exists():
        eng.run_sync(eng.unlock("pw-for-tests"))
    else:
        eng.run_sync(eng.create_vault("pw-for-tests"))
    eng.run_sync(eng.open_storage())
    eng.transport.latency = latency
    return eng


def count_uploads(eng):
    calls = []
    original = eng.transport.upload

    async def spy(*args, **kwargs):
        calls.append(1)
        return await original(*args, **kwargs)
    eng.transport.upload = spy
    return calls


def wait(job, timeout=30):
    deadline = time.time() + timeout
    while not job.finished and time.time() < deadline:
        time.sleep(0.02)
    return job.state


def download(eng, name, dest):
    rec = eng.db.child_by_name(ROOT_ID, name)
    assert wait(eng.enqueue_download(rec.id, str(dest))) == "done"
    return dest.read_bytes()


def test_resume_after_crash(tmp_path):
    base = tmp_path / "home"
    base.mkdir()
    src = tmp_path / "big.bin"
    payload = os.urandom(CHUNK * PIECES + 777)
    src.write_bytes(payload)

    eng = open_engine(base, latency=0.15)
    job = eng.enqueue_upload(str(src), ROOT_ID)
    deadline = time.time() + 20
    while time.time() < deadline:
        pending = eng.db.pending_uploads("app")
        if pending and len(eng.db.chunks(pending[0].file_id)) >= 4:
            break
        time.sleep(0.02)
    stored_before = len(eng.db.chunks(eng.db.pending_uploads("app")[0].file_id))
    assert 4 <= stored_before < PIECES + 1
    eng.shutdown()

    eng = open_engine(base)
    assert eng.db.child_by_name(ROOT_ID, "big.bin") is None
    calls = count_uploads(eng)
    assert eng.resume_uploads() == 1
    job = next(iter(eng.jobs.values()))
    assert wait(job) == "done", job.error
    assert job.resumed
    assert len(calls) <= PIECES + 1 - stored_before + 2
    assert download(eng, "big.bin", tmp_path / "out.bin") == payload
    assert eng.db.pending_uploads() == []
    eng.shutdown()


def test_retry_after_network_failure_continues(tmp_path):
    base = tmp_path / "home"
    base.mkdir()
    src = tmp_path / "video.mp4"
    payload = os.urandom(CHUNK * PIECES + 5)
    src.write_bytes(payload)
    eng = open_engine(base)
    original = eng.transport.upload
    sent = []

    async def flaky(*args, **kwargs):
        if len(sent) >= 5:
            raise ConnectionError("network down")
        sent.append(1)
        return await original(*args, **kwargs)
    eng.transport.upload = flaky
    job = eng.enqueue_upload(str(src), ROOT_ID)
    assert wait(job) == "failed"
    assert "Retry continues" in job.error
    pending = eng.db.pending_uploads("app")
    assert len(pending) == 1 and len(eng.db.chunks(pending[0].file_id)) >= 4

    eng.transport.upload = original
    calls = count_uploads(eng)
    retry = eng.retry_job(job.id)
    assert wait(retry) == "done", retry.error
    assert len(calls) <= PIECES + 1 - 4
    assert download(eng, "video.mp4", tmp_path / "out.mp4") == payload
    eng.shutdown()


def test_changed_source_starts_over(tmp_path):
    base = tmp_path / "home"
    base.mkdir()
    src = tmp_path / "doc.bin"
    src.write_bytes(os.urandom(CHUNK * PIECES))
    eng = open_engine(base, latency=0.15)
    eng.enqueue_upload(str(src), ROOT_ID)
    deadline = time.time() + 20
    while time.time() < deadline:
        pending = eng.db.pending_uploads("app")
        if pending and len(eng.db.chunks(pending[0].file_id)) >= 3:
            break
        time.sleep(0.02)
    eng.shutdown()

    changed = os.urandom(CHUNK * 3)
    src.write_bytes(changed)
    eng = open_engine(base)
    assert eng.resume_uploads() == 0
    assert eng.db.pending_uploads() == []
    assert wait(eng.enqueue_upload(str(src), ROOT_ID)) == "done"
    assert download(eng, "doc.bin", tmp_path / "out.bin") == changed
    eng.shutdown()

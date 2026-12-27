import io
import json
import os
import zipfile
import shutil
import sys
import time
from pathlib import Path

import httpx

from tdrive.config import Settings
from tdrive.db import ROOT_ID
from tdrive.engine import Engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "android" / "app" / "src" / "main" / "python"))
import tdrive_mobile  # noqa: E402

CHUNK = 64 * 1024


def wait(job, timeout=30):
    deadline = time.time() + timeout
    while not job.finished and time.time() < deadline:
        time.sleep(0.02)
    assert job.state == "done", job.error


def test_phone_restores_browses_streams_and_refreshes(tmp_path):
    pc_dir = tmp_path / "pc"
    pc_dir.mkdir()
    pc = Engine(pc_dir, Settings(), demo=True, chunk_size=CHUNK)
    pc.start()
    pc.run_sync(pc.create_vault("phone-test-pw"))
    pc.run_sync(pc.open_storage())
    pc.transport.latency = 0
    videos = pc.db.mkdir(ROOT_ID, "Videos")
    payload = os.urandom(CHUNK * 3 + 17)
    src = tmp_path / "clip.mp4"
    src.write_bytes(payload)
    wait(pc.enqueue_upload(str(src), videos))
    pc.run_sync(pc.backup_index())

    phone_files = tmp_path / "phone"
    shutil.copytree(pc_dir / "blobs", phone_files / "tdrive" / "blobs")
    tdrive_mobile._state.update({"engine": None, "server": None, "port": 0, "jobs": {}})
    tdrive_mobile.init(str(phone_files), "", True)
    assert tdrive_mobile.status() == "need_unlock_new"
    assert tdrive_mobile.unlock("phone-test-pw") == "ready"
    assert tdrive_mobile.status() == "ready"

    root = json.loads(tdrive_mobile.list_folder(ROOT_ID))
    assert [i["name"] for i in root["items"]] == ["Videos"]
    inner = json.loads(tdrive_mobile.list_folder(root["items"][0]["id"]))
    clip = inner["items"][0]
    assert clip["name"] == "clip.mp4" and clip["kind"] == "videos"
    assert [p["name"] for p in inner["path"]] == ["My Drive", "Videos"]
    assert json.loads(tdrive_mobile.list_section("cat:videos"))["items"][0]["location"] == "My Drive / Videos"

    url = tdrive_mobile.stream_url(clip["id"])
    with httpx.Client(timeout=30) as c:
        assert c.get(url).content == payload
        r = c.get(url, headers={"Range": f"bytes={CHUNK - 5}-"})
        assert r.status_code == 206 and r.content == payload[CHUNK - 5:]

    dest = tmp_path / "saved.mp4"
    job_id = tdrive_mobile.download(clip["id"], str(dest))
    deadline = time.time() + 30
    while json.loads(tdrive_mobile.job_status(job_id))["state"] not in ("done", "failed") and time.time() < deadline:
        time.sleep(0.05)
    assert dest.read_bytes() == payload

    folder = root["items"][0]
    link = tdrive_mobile._ShareLink("zip-test-token-123456", folder["id"], folder["name"], 0,
                                    time.time() + 600, is_dir=True)
    tdrive_mobile._state["links"][link.token] = link
    with httpx.Client(timeout=30) as c:
        z = c.get(f"http://127.0.0.1:{tdrive_mobile._state['port']}/s/{link.token}/zip")
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    assert int(z.headers["content-length"]) == len(z.content)
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        assert zf.namelist() == ["clip.mp4"] and zf.read("clip.mp4") == payload

    time.sleep(1.1)
    pc.db.mkdir(ROOT_ID, "New on PC")
    pc.run_sync(pc.backup_index())
    shutil.copy(pc_dir / "blobs" / "-1" / "backup.bin", phone_files / "tdrive" / "blobs" / "-1" / "backup.bin")
    shutil.copy(pc_dir / "blobs" / "-1" / "backup.txt", phone_files / "tdrive" / "blobs" / "-1" / "backup.txt")
    assert tdrive_mobile.refresh() is True
    names = [i["name"] for i in json.loads(tdrive_mobile.list_folder(ROOT_ID))["items"]]
    assert "New on PC" in names
    assert tdrive_mobile.refresh() is False
    assert pc.db.pending_deletes() == []

    tdrive_mobile._engine().shutdown()
    tdrive_mobile._state["server"].shutdown()
    pc.shutdown()


def test_phone_imports_a_public_drive_link_and_the_pc_gets_it(tmp_path):
    from test_gdrive import FakePublicGoogle
    from tdrive.gdrive import PublicDrive

    pc_dir = tmp_path / "pc"
    pc_dir.mkdir()
    pc = Engine(pc_dir, Settings(), demo=True, chunk_size=CHUNK)
    pc.start()
    pc.run_sync(pc.create_vault("phone-drive-pw"))
    pc.run_sync(pc.open_storage())
    pc.transport.latency = 0
    pc.db.mkdir(ROOT_ID, "Docs")
    pc.run_sync(pc.backup_index())

    phone_files = tmp_path / "phone"
    shutil.copytree(pc_dir / "blobs", phone_files / "tdrive" / "blobs")
    tdrive_mobile._state.update({"engine": None, "server": None, "port": 0, "jobs": {}, "gdrive": None, "gmove": None})
    tdrive_mobile.init(str(phone_files), "", True)
    assert tdrive_mobile.unlock("phone-drive-pw") == "ready"
    eng = tdrive_mobile._engine()

    g = FakePublicGoogle()
    g.folders["Pub2AbCdEfGhIjKl"] = ("Course 101", [
        g.entry("Pq1AbCdEfGhIjKlM", "past questions.pdf", "https://drive.google.com/file/d/Pq1AbCdEfGhIjKlM/view",
                "application/pdf"),
        g.entry("Sk1AbCdEfGhIjKlM", "skip.pdf", "https://drive.google.com/file/d/Sk1AbCdEfGhIjKlM/view",
                "application/pdf")])
    data = os.urandom(CHUNK * 2 + 3)
    g.files["Pq1AbCdEfGhIjKlM"] = ("past questions.pdf", data)
    g.files["Sk1AbCdEfGhIjKlM"] = ("skip.pdf", b"no")

    async def make():
        return PublicDrive(httpx.AsyncClient(transport=httpx.MockTransport(g.handler), follow_redirects=True))
    tdrive_mobile._state["gdrive"] = eng.run_sync(make())

    opened = json.loads(tdrive_mobile.gdrive_open("https://drive.google.com/drive/folders/Pub2AbCdEfGhIjKl"))
    assert opened["folder"] and opened["name"] == "Course 101"
    kids = json.loads(tdrive_mobile.gdrive_children(opened["meta"]["id"]))
    assert [k["name"] for k in kids] == ["past questions.pdf", "skip.pdf"]
    tree = [{"meta": opened["meta"], "state": "some", "children": [
        {"meta": kids[0], "state": "all", "children": []}, {"meta": kids[1], "state": "none", "children": []}]}]
    tdrive_mobile.gdrive_import(json.dumps(tree))
    deadline = time.time() + 30
    while json.loads(tdrive_mobile.gdrive_status())["phase"] in ("scanning", "moving") and time.time() < deadline:
        time.sleep(0.05)
    status = json.loads(tdrive_mobile.gdrive_status())
    assert status["phase"] == "done" and status["files_done"] == 1, status
    assert eng.db.resolve_path("/Google Drive/Course 101/past questions.pdf").size == len(data)
    assert eng.db.resolve_path("/Google Drive/Course 101/skip.pdf") is None

    time.sleep(0.5)
    shutil.copytree(phone_files / "tdrive" / "blobs", pc_dir / "blobs", dirs_exist_ok=True)
    assert pc.run_sync(pc.import_journal()) >= 1
    rec = pc.db.resolve_path("/Google Drive/Course 101/past questions.pdf")
    assert rec is not None and rec.size == len(data)

    eng.shutdown()
    tdrive_mobile._state["server"].shutdown()
    pc.shutdown()
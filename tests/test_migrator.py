import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path

from tdrive.config import Settings
from tdrive.db import ROOT_ID
from tdrive.engine import Engine

CHUNK = 64 * 1024
SCRIPT = Path(__file__).resolve().parents[1] / "gdrive-migrator" / "migrate_drive.py"


def load_script():
    spec = importlib.util.spec_from_file_location("migrate_drive", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Call:
    def __init__(self, result):
        self.result = result

    def execute(self, num_retries=0):
        return self.result


class FakeFiles:
    def __init__(self, items):
        self.items = items

    def list(self, q, fields, pageSize, pageToken, supportsAllDrives, includeItemsFromAllDrives):
        if q.startswith("sharedWithMe"):
            hits = [i for i in self.items if i.get("shared")]
        else:
            parent = q.split("'")[1]
            hits = [i for i in self.items if i["parent"] == parent]
        return Call({"files": [{k: v for k, v in i.items() if k not in ("data", "parent", "shared")} for i in hits]})


class FakeService:
    def __init__(self, items):
        self._files = FakeFiles(items)

    def files(self):
        return self._files


def item(fid, name, parent, mime="application/octet-stream", data=None, shared=False, md5=None):
    out = {"id": fid, "name": name, "parent": parent, "mimeType": mime, "shared": shared}
    if data is not None:
        out.update(data=data, size=str(len(data)), md5Checksum=md5 or hashlib.md5(data).hexdigest())
    return out


def read_all(eng, rec):
    async def collect():
        out = bytearray()
        async for piece in eng.iter_range(rec, 0, rec.size - 1):
            out += piece
        return bytes(out)
    return eng.run_sync(collect())


def test_migrator_moves_files_into_their_own_tdrive_folder(tmp_path, monkeypatch):
    pc_dir = tmp_path / "pc"
    pc_dir.mkdir()
    pc = Engine(pc_dir, Settings(), demo=True, chunk_size=CHUNK)
    pc.start()
    pc.run_sync(pc.create_vault("mig-pw"))
    pc.run_sync(pc.open_storage())
    pc.transport.latency = 0
    pc.db.mkdir(ROOT_ID, "Docs")
    pc.run_sync(pc.backup_index())

    video = os.urandom(CHUNK * 3 + 7)
    items = [
        item("f1", "Holiday", "root", "application/vnd.google-apps.folder"),
        item("v1", "clip.mp4", "f1", "video/mp4", video),
        item("f2", "Day 2", "f1", "application/vnd.google-apps.folder"),
        item("n1", "a/b.txt", "f2", "text/plain", b"notes"),
        item("d1", "Budget", "root", "application/vnd.google-apps.spreadsheet"),
        item("s1", "shared.pdf", "elsewhere", "application/pdf", b"pdf!", shared=True),
        item("x1", "bad.bin", "root", data=b"xyz", md5="0" * 32),
    ]
    blobs = {i["id"]: i.get("data", b"") for i in items}
    mod = load_script()
    engines = []

    def fake_engine(base):
        run_dir = tmp_path / f"mig{len(engines)}"
        shutil.copytree(pc_dir / "blobs", run_dir / "blobs", dirs_exist_ok=True)
        eng = Engine(run_dir, Settings(), demo=True, chunk_size=CHUNK, read_only=True)
        eng.start()
        engines.append(eng)
        return eng

    def fake_download(service, it, dest):
        dest.write_bytes(blobs[it["id"]])

    temps = []
    real_mkdtemp = mod.tempfile.mkdtemp

    def tracked_mkdtemp(prefix=""):
        path = real_mkdtemp(prefix=prefix, dir=str(tmp_path))
        temps.append(Path(path))
        return path

    monkeypatch.setattr(mod, "drive_service", lambda: FakeService(items))
    monkeypatch.setattr(mod, "telegram_engine", fake_engine)
    monkeypatch.setattr(mod, "download", fake_download)
    monkeypatch.setattr(mod.tempfile, "mkdtemp", tracked_mkdtemp)
    monkeypatch.setenv("TDRIVE_PASSWORD", "mig-pw")
    monkeypatch.setenv("MIGRATED_FILE", str(tmp_path / "migrated.json"))

    try:
        assert mod.main() == 0
        assert all(not t.exists() for t in temps)
        ledger = json.loads((tmp_path / "migrated.json").read_text())["files"]
        assert ledger["v1"]["status"] == "uploaded" and ledger["v1"]["parts"] == 4
        assert len(ledger["v1"]["message_ids"]) == 4
        assert ledger["v1"]["tdrive_path"] == "/Google Drive/Holiday/clip.mp4"
        assert ledger["x1"]["status"] == "failed"
        assert "d1" not in ledger

        shutil.copytree(tmp_path / "mig0" / "blobs", pc_dir / "blobs", dirs_exist_ok=True)
        pc.run_sync(pc.import_journal())
        rec = pc.db.resolve_path("/Google Drive/Holiday/clip.mp4")
        assert rec is not None and read_all(pc, rec) == video
        assert read_all(pc, pc.db.resolve_path("/Google Drive/Holiday/Day 2/a_b.txt")) == b"notes"
        assert read_all(pc, pc.db.resolve_path("/Google Drive/shared.pdf")) == b"pdf!"
        assert pc.db.resolve_path("/Google Drive/bad.bin") is None
        assert pc.db.resolve_path("/Docs") is not None

        uploads = len(list((pc_dir / "blobs").rglob("*")))
        assert mod.main() == 0
        assert len(list((tmp_path / "mig1" / "blobs").rglob("*"))) == uploads
        shutil.copytree(tmp_path / "mig1" / "blobs", pc_dir / "blobs", dirs_exist_ok=True)
        assert pc.run_sync(pc.import_journal()) == 0
        assert len(pc.db.children(pc.db.resolve_path("/Google Drive/Holiday").id)) == 2
    finally:
        for eng in engines:
            if eng._thread.is_alive():
                eng.shutdown()
        pc.shutdown()

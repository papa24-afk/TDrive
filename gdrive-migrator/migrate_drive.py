"""Copies Google Drive files into TDrive through Telegram Saved Messages.

Files are encrypted and split exactly like the TDrive apps do it, stored in Saved Messages ("me"), and announced
with an encrypted "#tdrive-added" note so the TDrive desktop app adds them to its "Google Drive" folder.
Progress is recorded in migrated.json, so later runs skip files that are already done.
"""
import base64
import hashlib
import io
import json
import logging
import mimetypes
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Iterator, Optional

FROZEN = getattr(sys, "frozen", False)
HERE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
if not FROZEN:
    sys.path.insert(0, str(HERE.parent))

from tdrive.chunker import aiter_file_chunks
from tdrive.config import Settings
from tdrive.credentials import builtin as builtin_credentials
from tdrive.engine import Engine

SESSION_FILE = HERE / "telegram-session.txt"

FOLDER = "application/vnd.google-apps.folder"
NATIVE_PREFIX = "application/vnd.google-apps."
SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
FIELDS = "nextPageToken, files(id, name, mimeType, size, md5Checksum, modifiedTime)"

log = logging.getLogger("migrate")


def env(name: str, default: Optional[str] = None) -> str:
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if default is not None:
        return default
    raise SystemExit(f"Missing environment variable {name}. See SETUP_GUIDE.md.")


def interactive() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


def ask(name: str, prompt: str, secret: bool = False, optional: bool = False) -> str:
    """The environment variable if set, otherwise a question in the console window."""
    value = os.environ.get(name, "").strip()
    if value or not interactive():
        return value if (value or optional) else env(name)
    import getpass

    while True:
        value = (getpass.getpass(prompt) if secret else input(prompt)).strip()
        if value or optional:
            os.environ[name] = value
            return value


def safe_name(name: str) -> str:
    name = (name or "").replace("/", "_").replace("\\", "_").replace("\x00", "").strip()
    return name if name not in ("", ".", "..") else "Untitled"


DEST_ROOT = safe_name(os.environ.get("TDRIVE_FOLDER", "").strip() or "Google Drive")


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


class Ledger:
    """migrated.json: one record per Google file, written after every change so a stopped run loses nothing."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict = {"files": {}}
        if path.exists():
            self.data = json.loads(path.read_text("utf-8"))
            self.data.setdefault("files", {})

    def done(self, file_id: str) -> bool:
        return self.data["files"].get(file_id, {}).get("status") == "uploaded"

    def record(self, file_id: str, **fields) -> None:
        self.data["files"].setdefault(file_id, {"file_id": file_id}).update(fields)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1), "utf-8")
        tmp.replace(self.path)


def drive_service():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    raw = ask("GDRIVE_CREDENTIALS", "Path to the Google service account JSON file: ").strip('"').strip()
    if os.path.isfile(raw):
        info = json.loads(Path(raw).read_text("utf-8"))
    else:
        try:
            info = json.loads(base64.b64decode(raw))
        except Exception:
            info = json.loads(raw)
    creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    log.info("Google service account: %s", info.get("client_email", "?"))
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def list_query(service, query: str) -> Iterator[dict]:
    page = None
    while True:
        result = service.files().list(q=query, fields=FIELDS, pageSize=1000, pageToken=page,
                                      supportsAllDrives=True, includeItemsFromAllDrives=True).execute(num_retries=5)
        yield from result.get("files", [])
        page = result.get("nextPageToken")
        if not page:
            return


def scan(service, folder_id: str) -> list[dict]:
    """Every file below the start point, each with 'path': its folder path relative to the start."""
    if folder_id == "root":
        starts = [(f, "") for f in list_query(service, "'root' in parents and trashed = false")]
        starts += [(f, "") for f in list_query(service, "sharedWithMe and trashed = false")]
    else:
        meta = service.files().get(fileId=folder_id, fields="id, name, mimeType, size, md5Checksum, modifiedTime",
                                   supportsAllDrives=True).execute(num_retries=5)
        starts = [(meta, "")]
    files: list[dict] = []
    seen: set[str] = set()
    pending = list(starts)
    while pending:
        item, path = pending.pop(0)
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        item["name"] = safe_name(item["name"])
        if item["mimeType"] == FOLDER:
            sub = f"{path}/{item['name']}" if path else item["name"]
            log.info("Scanning %s", sub)
            q = f"'{item['id']}' in parents and trashed = false"
            pending.extend((child, sub) for child in list_query(service, q))
        else:
            item["path"] = path
            files.append(item)
    return files


def download(service, item: dict, dest: Path) -> None:
    from googleapiclient.http import MediaIoBaseDownload

    request = service.files().get_media(fileId=item["id"], supportsAllDrives=True)
    size = int(item.get("size") or 0)
    last = time.monotonic()
    with io.FileIO(dest, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request, chunksize=32 * 1024 * 1024)
        done = False
        while not done:
            status, done = downloader.next_chunk(num_retries=8)
            if status and time.monotonic() - last > 15:
                last = time.monotonic()
                log.info("    downloaded %s of %s", human(status.resumable_progress), human(size))


def md5_of(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def telegram_engine(base: Path) -> Engine:
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    settings = Settings()
    builtin = builtin_credentials() or (0, "")
    settings.api_id = int(os.environ.get("TELEGRAM_API_ID", "").strip() or builtin[0] or ask(
        "TELEGRAM_API_ID", "Telegram API ID: "))
    settings.api_hash = os.environ.get("TELEGRAM_API_HASH", "").strip() or builtin[1] or ask(
        "TELEGRAM_API_HASH", "Telegram API hash: ")
    settings.upload_workers = int(env("UPLOAD_WORKERS", "4"))
    session = os.environ.get("TELEGRAM_SESSION", "").strip()
    if not session and SESSION_FILE.exists():
        session = SESSION_FILE.read_text("utf-8").strip()
    base.mkdir(parents=True, exist_ok=True)
    eng = Engine(base, settings, read_only=True)
    eng.client = TelegramClient(StringSession(session), settings.api_id, settings.api_hash)
    eng.start()
    if not eng.run_sync(eng.connect(), timeout=60):
        if not interactive():
            eng.shutdown()
            raise SystemExit("TELEGRAM_SESSION is not signed in. Make a new one with make_session.py.")
        import getpass

        print("Sign in to Telegram (the same account TDrive uses).")
        eng.run_sync(eng.client.start(
            phone=lambda: input("Phone number with country code: ").strip(),
            code_callback=lambda: input("Login code from Telegram: ").strip(),
            password=lambda: getpass.getpass("Two-step verification password: ")))
        SESSION_FILE.write_text(eng.client.session.save(), "utf-8")
        print(f"Saved the sign-in to {SESSION_FILE.name} next to this program, so you only sign in once.")
        print("That file gives access to your Telegram account: do not share it. Delete it to sign out.")
    log.info("Telegram account: %s", eng.run_sync(eng.account_name(), timeout=60))
    return eng


def open_tdrive(eng: Engine) -> None:
    from tdrive.crypto import WrongPassword

    while True:
        password = ask("TDRIVE_PASSWORD", "TDrive password: ", secret=True)
        try:
            eng.run_sync(eng.restore_index(password), timeout=300)
            break
        except WrongPassword:
            if not interactive():
                raise SystemExit("TDRIVE_PASSWORD does not match your TDrive.")
            print("That is not your TDrive password. Try again.")
            os.environ.pop("TDRIVE_PASSWORD", None)
        except FileNotFoundError:
            raise SystemExit("No TDrive index backup was found in Saved Messages. Open the TDrive desktop app "
                             "once and use Settings > Back up index now, then run this again.")
    eng.run_sync(eng.open_storage(), timeout=120)
    added = eng.run_sync(eng.import_journal(), timeout=300)
    if added:
        log.info("Picked up %d item(s) added after the last index backup", added)
    if eng.db.resolve_path(f"/{DEST_ROOT}") is None:
        folder = eng.db.mkdirs(f"/{DEST_ROOT}")
        eng.run_sync(eng.send_journal([folder]), timeout=300)
        log.info("Created the TDrive folder \"%s\"", DEST_ROOT)


def store(eng: Engine, item: dict, path: Path) -> dict:
    """Uploads one downloaded file into TDrive and announces it. Returns what migrated.json records."""
    folder = f"/{DEST_ROOT}/{item['path']}" if item["path"] else f"/{DEST_ROOT}"
    parent = eng.db.mkdirs(folder)
    name = eng.db.unique_name(parent, item["name"])
    mime = item["mimeType"] if item["mimeType"] != "application/octet-stream" else None
    mime = mime or mimetypes.guess_type(name)[0]
    size = path.stat().st_size
    job = eng.new_job("upload", name, size)
    rec = eng.run_sync(eng.store_stream(parent, name, aiter_file_chunks(path, eng.chunk_size), job,
                                        replace=False, mime=mime), timeout=None)
    chunks = eng.db.chunks(rec.id)
    if rec.size != size or sum(c.size for c in chunks) != size:
        raise RuntimeError("TDrive did not store the whole file")
    eng.run_sync(eng.send_journal([rec.id]), timeout=300)
    return {"tdrive_path": f"{folder}/{name}", "message_ids": [c.message_id for c in chunks],
            "parts": len(chunks)}


def already_in_tdrive(eng: Engine, item: dict) -> bool:
    folder = f"/{DEST_ROOT}/{item['path']}" if item["path"] else f"/{DEST_ROOT}"
    rec = eng.db.resolve_path(f"{folder}/{item['name']}")
    return rec is not None and not rec.is_dir and rec.size == int(item.get("size") or -1)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("googleapiclient").setLevel(logging.ERROR)
    ledger = Ledger(Path(env("MIGRATED_FILE", str(HERE / "migrated.json"))))
    max_minutes = float(env("MAX_MINUTES", "0"))
    started = time.monotonic()

    if interactive():
        print("TDrive Google Drive migrator. Files go to the TDrive folder \"%s\"." % DEST_ROOT)
        print("Progress is saved in %s, so you can stop (Ctrl+C) and run it again later.\n" % ledger.path.name)
    service = drive_service()
    folder_id = ask("DRIVE_FOLDER_ID", "Google folder ID to move (press Enter for everything shared with the "
                                       "service account): ", optional=True) or "root"
    files = scan(service, folder_id)
    total = len(files)
    log.info("Found %d files (%s)", total, human(sum(int(f.get("size") or 0) for f in files)))

    work = Path(tempfile.mkdtemp(prefix="gdrive-migrator-"))
    eng: Optional[Engine] = None
    counts = {"done": 0, "skipped": 0, "failed": 0}
    try:
        eng = telegram_engine(work / "tdrive")
        open_tdrive(eng)
        for n, item in enumerate(files, start=1):
            tag = f"[{n}/{total}]"
            label = f"{item['path']}/{item['name']}" if item["path"] else item["name"]
            if max_minutes and (time.monotonic() - started) / 60 > max_minutes:
                log.info("%s Stopping: time limit reached. Run again to continue.", tag)
                break
            if ledger.done(item["id"]):
                log.info("%s Skipped (already migrated): %s", tag, label)
                counts["skipped"] += 1
                continue
            if item["mimeType"].startswith(NATIVE_PREFIX):
                log.info("%s Skipped (Google Docs/Sheets/Slides file): %s", tag, label)
                counts["skipped"] += 1
                continue
            if already_in_tdrive(eng, item):
                log.info("%s Skipped (already in TDrive): %s", tag, label)
                ledger.record(item["id"], name=label, size=int(item.get("size") or 0), status="uploaded",
                              uploaded_at=int(time.time()), note="found in TDrive")
                counts["skipped"] += 1
                continue
            temp = work / f"{item['id']}.bin"
            try:
                log.info("%s Downloading: %s (%s)", tag, label, human(int(item.get("size") or 0)))
                download(service, item, temp)
                got = temp.stat().st_size
                if item.get("size") and got != int(item["size"]):
                    raise RuntimeError(f"got {got} of {item['size']} bytes from Google")
                if item.get("md5Checksum") and md5_of(temp) != item["md5Checksum"]:
                    raise RuntimeError("download did not match Google's checksum")
                log.info("%s Uploading: %s", tag, label)
                result = store(eng, item, temp)
                ledger.record(item["id"], name=label, size=got, status="uploaded",
                              uploaded_at=int(time.time()), **result)
                log.info("%s Done: %s -> %s (%d part%s)", tag, label, result["tdrive_path"], result["parts"],
                         "" if result["parts"] == 1 else "s")
                counts["done"] += 1
            except Exception as e:
                log.error("%s Failed: %s: %s", tag, label, str(e) or e.__class__.__name__)
                ledger.record(item["id"], name=label, size=int(item.get("size") or 0), status="failed",
                              error=str(e)[:300], failed_at=int(time.time()))
                counts["failed"] += 1
            finally:
                temp.unlink(missing_ok=True)
    finally:
        if eng is not None:
            eng.shutdown()
        shutil.rmtree(work, ignore_errors=True)
    log.info("Finished: %d moved, %d skipped, %d failed", counts["done"], counts["skipped"], counts["failed"])
    if counts["done"]:
        log.info("The TDrive desktop app adds them to its \"%s\" folder within a minute (or press Refresh).",
                 DEST_ROOT)
    return 0


def run() -> int:
    code = 1
    try:
        code = main()
    except KeyboardInterrupt:
        print("\nStopped. Run it again to continue where it left off.")
    except SystemExit as e:
        if e.code not in (None, 0):
            print(f"\n{e.code}")
        code = 0 if e.code in (None, 0) else 1
    except Exception as e:
        if os.environ.get("MIGRATOR_DEBUG"):
            log.exception("Stopped because of an error")
        else:
            log.error("Stopped because of an error: %s", str(e) or e.__class__.__name__)
            if "invalid_grant" in str(e):
                log.error("Google rejected the service account key. Download a new JSON key for it.")
    if FROZEN and interactive():
        try:
            input("\nPress Enter to close.")
        except (EOFError, KeyboardInterrupt):
            pass
    return code


if __name__ == "__main__":
    sys.exit(run())

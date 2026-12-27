import argparse
import getpass
import logging
import sys
import time
from pathlib import Path

from .config import Settings, data_dir


def _engine(demo: bool):
    from .engine import Engine

    base = data_dir() / "demo" if demo else data_dir()
    base.mkdir(parents=True, exist_ok=True)
    settings = Settings.load(base)
    engine = Engine(base, settings, demo=demo)
    engine.start()
    if not demo:
        if engine.api_credentials() is None:
            settings.api_id = int(input("API ID: ").strip())
            settings.api_hash = input("API hash: ").strip()
            settings.save(base)
        if not engine.run_sync(engine.connect()):
            engine.run_sync(engine.send_code(input("Phone (international format): ").strip()))
            if not engine.run_sync(engine.sign_in_code(input("Login code: ").strip())):
                engine.run_sync(engine.sign_in_password(getpass.getpass("Two-step password: ")))
    if engine.vault.exists():
        engine.run_sync(engine.unlock(getpass.getpass("Encryption password: ")))
    else:
        pw = getpass.getpass("New encryption password: ")
        if pw != getpass.getpass("Confirm: "):
            sys.exit("Passwords do not match")
        engine.run_sync(engine.create_vault(pw))
    for problem in engine.run_sync(engine.open_storage()):
        print("warning:", problem)
    return engine


def _wait(engine, job) -> None:
    while not job.finished:
        print(f"\r{job.name}: {job.done / max(job.total, 1):6.1%}  {job.speed / 1048576:6.2f} MB/s", end="", flush=True)
        time.sleep(0.5)
    print(f"\r{job.name}: {job.state} {job.error}".ljust(70))


def main() -> None:
    parser = argparse.ArgumentParser(prog="tdrive", description="Telegram-backed encrypted drive")
    parser.add_argument("--demo", action="store_true", help="use local folder storage instead of Telegram")
    parser.add_argument("--minimized", action="store_true", help="start in the system tray")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("login", help="sign in and unlock, then exit")
    p = sub.add_parser("upload", help="upload a local file")
    p.add_argument("path")
    p.add_argument("--to", default="/", help="remote folder")
    p = sub.add_parser("ls", help="list a remote folder")
    p.add_argument("path", nargs="?", default="/")
    p = sub.add_parser("get", help="download a remote file")
    p.add_argument("remote")
    p.add_argument("local")
    sub.add_parser("serve", help="run only the WebDAV server")
    p = sub.add_parser("mount", help="mount as a local disk through WinFsp")
    p.add_argument("letter", nargs="?", default=None, help="drive letter, for example T:")
    args = parser.parse_args()

    if args.cmd is None:
        from .ui.app import run
        sys.exit(run(demo=args.demo, minimized=args.minimized))

    logging.basicConfig(level=logging.WARNING)
    engine = _engine(args.demo)
    db = engine.db
    try:
        if args.cmd == "upload":
            folder = db.resolve_path(args.to)
            if folder is None or not folder.is_dir:
                sys.exit(f"No such folder: {args.to}")
            job = engine.enqueue_upload(str(Path(args.path)), folder.id)
            _wait(engine, job)
            rec = db.child_by_name(folder.id, Path(args.path).name)
            if rec:
                for c in db.chunks(rec.id):
                    print(f"  chunk {c.chunk_index}: channel {c.channel_id} message {c.message_id} "
                          f"nonce {c.nonce.hex()} size {c.size}")
        elif args.cmd == "ls":
            folder = db.resolve_path(args.path)
            if folder is None:
                sys.exit(f"No such path: {args.path}")
            for rec in db.children(folder.id) if folder.is_dir else [folder]:
                kind = "dir " if rec.is_dir else "file"
                print(f"{kind} {rec.size:>14,}  {rec.name}")
        elif args.cmd == "get":
            rec = db.resolve_path(args.remote)
            if rec is None:
                sys.exit(f"No such path: {args.remote}")
            _wait(engine, engine.enqueue_download(rec.id, args.local))
        elif args.cmd == "serve":
            from .webdav import WebDAVServer

            server = WebDAVServer(engine, engine.settings.webdav_host, engine.settings.webdav_port)
            if not server.start():
                sys.exit(server.error)
            print(f"WebDAV running at {server.url}  (Ctrl+C to stop)")
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                server.stop()
        elif args.cmd == "mount":
            from .drive import DriveMount

            drive = DriveMount(engine, args.letter or engine.settings.drive_letter)
            if not drive.start():
                sys.exit(drive.error)
            print(f"Mounted TDrive as {drive.letter}  (Ctrl+C to unmount)")
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                while drive.busy():
                    print(f"\rWaiting for {drive.busy()} upload(s)...", end="", flush=True)
                    time.sleep(1)
                drive.stop()
    finally:
        engine.shutdown()


if __name__ == "__main__":
    main()

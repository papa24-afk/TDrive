import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path

APP_NAME = "TDrive"
CHUNK_SIZE = 20 * 1024 * 1024
SAVED_MESSAGES = 0


def data_dir() -> Path:
    override = os.environ.get("TDRIVE_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", str(Path.home()))) / APP_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "tdrive"
    base.mkdir(parents=True, exist_ok=True)
    return base


@dataclass
class Settings:
    api_id: int = 0
    api_hash: str = ""
    webdav_host: str = "127.0.0.1"
    webdav_port: int = 8080
    share_port: int = 8091
    upload_workers: int = 3
    download_workers: int = 4
    parallel_files: int = 2
    cache_chunks: int = 4
    view_mode: str = "grid"
    quota_gb: int = 100 * 1024
    trash_retention_days: int = 30
    quota_custom: bool = False
    drive_letter: str = "T:"
    auto_mount: bool = True
    drive_opened: bool = False
    relay_url: str = ""
    relay_key: str = ""
    relay_proxy: str = ""

    @classmethod
    def load(cls, base: Path) -> "Settings":
        path = base / "settings.json"
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f.name for f in fields(cls)}
        if raw.get("quota_gb") == 1024 and not raw.get("quota_custom"):
            raw["quota_gb"] = 100 * 1024
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self, base: Path) -> None:
        path = base / "settings.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), "utf-8")
        os.replace(tmp, path)


@dataclass
class Target:
    channel_id: int
    bot_token: str = ""
    upload_enabled: bool = True

    @property
    def label(self) -> str:
        return "Saved Messages" if self.channel_id == SAVED_MESSAGES else str(self.channel_id)

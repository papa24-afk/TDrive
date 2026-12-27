"""Moves files out of the OneDrive or iCloud Drive folder that Microsoft's and Apple's Windows apps keep in sync.

Online-only files are fetched by the sync app when they are read. Removing a file sends it to the Windows Recycle Bin,
and the sync app then removes it from the cloud account, which keeps its own copy for a while."""
import asyncio
import ctypes
import os
import stat
import subprocess
from pathlib import Path
from typing import AsyncIterator, Optional

from .gdrive import FOLDER, GoogleDrive, GoogleError, _guess_mime
from .links import SERVICE_NAMES

_ONLINE_ONLY = 0x400000 | 0x1000
_SKIP = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
_LINK_TAGS = (0xA000000C, 0xA0000003)


def onedrive_folders() -> list[Path]:
    """Folders of the OneDrive accounts signed in on this PC."""
    import winreg

    out = []
    try:
        accounts = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\OneDrive\Accounts")
    except OSError:
        return out
    with accounts:
        for i in range(winreg.QueryInfoKey(accounts)[0]):
            try:
                with winreg.OpenKey(accounts, winreg.EnumKey(accounts, i)) as key:
                    folder = winreg.QueryValueEx(key, "UserFolder")[0]
            except OSError:
                continue
            if folder and os.path.isdir(folder):
                out.append(Path(folder))
    return out


def icloud_folders() -> list[Path]:
    folder = Path.home() / "iCloudDrive"
    return [folder] if folder.is_dir() else []


def sync_folders(service: str) -> list[Path]:
    if os.name != "nt":
        return []
    return onedrive_folders() if service == "onedrive" else icloud_folders()


class _FileOp(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_wchar_p),
                ("pTo", ctypes.c_wchar_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", ctypes.c_int),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p)]


def recycle(path: str) -> None:
    """Sends one file to the Windows Recycle Bin."""
    fo_delete, allow_undo, quiet = 3, 0x40, 0x4 | 0x10 | 0x400
    op = _FileOp(None, fo_delete, path + "\0", None, allow_undo | quiet, 0, None, None)
    ole = ctypes.windll.ole32
    started = ole.CoInitialize(None) >= 0
    try:
        code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    finally:
        if started:
            ole.CoUninitialize()
    if code or op.fAnyOperationsAborted or os.path.exists(path):
        raise GoogleError("The file is safe in TDrive, but Windows couldn't remove the original. It may be open in "
                          "another app.")


class SyncedFolder(GoogleDrive):
    """A sync folder in the shape GoogleMove expects.

    File ids hold the path, size and change time, so an edited file counts as a new one and is never removed on the
    strength of an older copy."""

    local = True

    def __init__(self, service: str, base: Path):
        self.service = service
        self.base = Path(os.path.abspath(base))
        self.keep_online_only = False
        if self.base == Path(self.base.anchor):
            raise GoogleError("Choose the sync folder itself, not a whole drive")

    @property
    def dest(self) -> str:
        return SERVICE_NAMES[self.service]

    async def close(self) -> None:
        pass

    def _path(self, item_id: str) -> tuple[str, Optional[tuple[int, int]]]:
        rel, *version = item_id.split(":", 1)[1].split("|")
        path = os.path.abspath(self.base / rel)
        if os.path.commonpath([path, self.base]) != str(self.base):
            raise GoogleError("That file is outside the sync folder")
        return path, (int(version[0]), int(version[1])) if version else None

    def _list(self, folder: str) -> list[dict]:
        out = []
        try:
            names = os.listdir(folder)
        except OSError as e:
            raise GoogleError(f"Couldn't open {folder}: {e.strerror}")
        for name in names:
            path = os.path.join(folder, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if st.st_file_attributes & _SKIP or st.st_reparse_tag in _LINK_TAGS or name == "Personal Vault.lnk":
                continue
            rel = os.path.relpath(path, self.base)
            if st.st_file_attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
                out.append({"id": f"{self.service}:{rel}", "name": name, "mimeType": FOLDER, "ownedByMe": True})
            else:
                out.append({"id": f"{self.service}:{rel}|{st.st_size}|{st.st_mtime_ns}", "name": name,
                            "mimeType": _guess_mime(name), "size": str(st.st_size), "ownedByMe": True})
        return sorted(out, key=lambda m: (m["mimeType"] != FOLDER, m["name"].lower()))

    async def children(self, folder_id: str) -> list[dict]:
        folder = str(self.base) if folder_id == "root" else self._path(folder_id)[0]
        return await asyncio.to_thread(self._list, folder)

    async def usage(self) -> tuple[int, int]:
        """Number of files and their total size, without fetching online-only files."""
        count = size = 0
        async for item in self.walk("root", ""):
            if item.mime != FOLDER:
                count += 1
                size += item.size
        return count, size

    @staticmethod
    def _check(path: str, version: Optional[tuple[int, int]]) -> os.stat_result:
        try:
            st = os.lstat(path)
        except OSError:
            raise GoogleError("The file is no longer there")
        if version != (st.st_size, st.st_mtime_ns):
            raise GoogleError("The file changed while it was being copied, so the original was left alone. Run the "
                              "move again.")
        return st

    async def download(self, file_id: str, piece: int = 1 << 20) -> AsyncIterator[bytes]:
        path, version = self._path(file_id)
        before = await asyncio.to_thread(self._check, path, version)
        try:
            f = await asyncio.to_thread(open, path, "rb")
            try:
                while data := await asyncio.to_thread(f.read, piece):
                    yield data
            finally:
                await asyncio.to_thread(f.close)
        except OSError as e:
            raise GoogleError(f"Couldn't read the file ({e.strerror}). If it is online-only, check that {self.dest} is "
                              "running and connected.")
        await asyncio.to_thread(self._check, path, version)
        if self.keep_online_only and before.st_file_attributes & _ONLINE_ONLY:
            await asyncio.to_thread(self._free_space, path)

    @staticmethod
    def _free_space(path: str) -> None:
        """Makes a file online-only again after reading it filled local disk space."""
        subprocess.run(["attrib", "+U", "-P", path], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)

    async def trash(self, file_id: str) -> None:
        path, version = self._path(file_id)
        await asyncio.to_thread(self._check, path, version)
        await asyncio.to_thread(recycle, path)

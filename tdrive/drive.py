"""Local disk mount, so TDrive appears in This PC next to C: and D:. TDriveFS holds the file logic; winfsp.py
connects it to the WinFsp native API."""

import asyncio
import errno
import itertools
import json
import logging
import os
import shutil
import stat
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from .chunker import aiter_file_chunks
from .db import FileRecord, NameConflict
from .engine import Engine, Job

log = logging.getLogger("tdrive.drive")

_IGNORED = {"desktop.ini", "thumbs.db"}
_O_ACCMODE = 3
_BLOCK = 4096


def _local_only(path: str) -> bool:
    """Office lock files and save-time temp files: kept on this PC while in use, never uploaded."""
    name = path.rpartition("/")[2].lower()
    return name.startswith("~$") or (name.startswith("~") and name.endswith(".tmp")) or \
        (name.startswith(".~lock.") and name.endswith("#"))


def _err(code: int) -> OSError:
    return OSError(code, os.strerror(code))


def _norm(path: str) -> str:
    return "/" + "/".join(p for p in path.replace("\\", "/").split("/") if p)


def _split(path: str) -> tuple[str, str]:
    parent, _, name = _norm(path).rpartition("/")
    return parent or "/", name


def _ns(t: Optional[float]) -> int:
    return int((t or 0) * 1_000_000_000)


class Staged:
    """A file being written through the drive. Writes land in a local file, then upload when the last handle closes."""

    def __init__(self, path: str, local: Optional[Path] = None):
        self.path = path
        self.local = local
        self.uploading_src: Optional[Path] = None
        self.fobj = None
        self.opens = 0
        self.dirty = False
        self.deleted = False
        self.uploading = False
        self.pending = False
        self.resume_id: Optional[int] = None
        self.local_only = _local_only(path)
        self.created = time.time()
        self.mtime = time.time()

    def source(self) -> Optional[Path]:
        return self.local or self.uploading_src

    def size(self) -> int:
        src = self.source()
        try:
            return os.path.getsize(src) if src else 0
        except OSError:
            return 0


class TDriveFS:
    """FUSE operations over the SQLite index. Reads stream chunks from Telegram; writes are staged then uploaded."""

    use_ns = True

    def __init__(self, engine: Engine, staging: Path, quota_bytes: int):
        self.engine = engine
        self.staging = staging
        self.staging.mkdir(parents=True, exist_ok=True)
        self.quota = quota_bytes
        self.lock = threading.RLock()
        self.staged: dict[str, Staged] = {}
        self.handles: dict[int, Optional[Staged]] = {}
        self._fh = itertools.count(1)
        self.fuse_ptr = None
        self.ready = threading.Event()

    @property
    def db(self):
        return self.engine.db

    def __call__(self, op: str, *args):
        fn = getattr(self, op, None)
        if fn is None or op.startswith("_"):
            raise _err(errno.ENOSYS)
        return fn(*args)

    def _attrs(self, is_dir: bool, size: int, ctime: float, mtime: float, atime: Optional[float] = None) -> dict:
        return {"st_mode": (stat.S_IFDIR | 0o777) if is_dir else (stat.S_IFREG | 0o666),
                "st_nlink": 2 if is_dir else 1, "st_size": size, "st_uid": 0, "st_gid": 0,
                "st_ctime": _ns(ctime), "st_mtime": _ns(mtime), "st_atime": _ns(atime or mtime),
                "st_blksize": _BLOCK, "st_blocks": (size + 511) // 512}

    def _rec_attrs(self, rec: FileRecord) -> dict:
        return self._attrs(rec.is_dir, 0 if rec.is_dir else rec.size, rec.created_at, rec.modified_at, rec.accessed_at)

    def _staged_attrs(self, st: Staged) -> dict:
        return self._attrs(False, st.size(), st.created, st.mtime)

    def _resolve(self, path: str) -> Optional[FileRecord]:
        return self.db.resolve_path(path)

    def _dir(self, path: str) -> FileRecord:
        rec = self._resolve(path)
        if rec is None:
            raise _err(errno.ENOENT)
        if not rec.is_dir:
            raise _err(errno.ENOTDIR)
        return rec

    def _sidecar(self, local: Path, path: str) -> None:
        local.with_suffix(".json").write_text(json.dumps({"path": path}), "utf-8")

    def _discard(self, local: Optional[Path]) -> None:
        if local is None:
            return
        for p in (local, local.with_suffix(".json")):
            try:
                os.remove(p)
            except OSError:
                pass

    def _close(self, st: Staged) -> None:
        if st.fobj is not None:
            try:
                st.fobj.close()
            except OSError:
                pass
            st.fobj = None

    def _materialize(self, st: Staged, truncate: bool = False) -> None:
        if st.local is None:
            local = self.staging / f"{uuid.uuid4().hex}.bin"
            if truncate:
                local.touch()
            elif st.uploading_src is not None:
                shutil.copyfile(st.uploading_src, local)
            else:
                rec = self._resolve(st.path)
                if rec is not None and not rec.is_dir and rec.size:
                    job = Job(0, "download", rec.name, rec.size)
                    job.quiet = True
                    self.engine.run_sync(self.engine.download_to(rec, local, job))
                else:
                    local.touch()
            self._sidecar(local, st.path)
            st.local = local
        elif truncate:
            self._close(st)
            os.truncate(st.local, 0)
        if st.fobj is None:
            st.fobj = open(st.local, "r+b")

    def _entry(self, path: str) -> Staged:
        st = self.staged.get(path)
        if st is None:
            st = Staged(path)
            self.staged[path] = st
        return st

    def statfs(self, path):
        used, count = self.db.usage()
        quota = max(1, self.engine.settings.quota_gb) * 1024 ** 3
        total = max(quota // _BLOCK, used // _BLOCK + 1)
        free = total - used // _BLOCK
        return {"f_bsize": _BLOCK, "f_frsize": _BLOCK, "f_blocks": total, "f_bfree": free, "f_bavail": free,
                "f_files": 10 ** 9, "f_ffree": 10 ** 9 - count, "f_favail": 10 ** 9 - count, "f_namemax": 255}

    def getattr(self, path, fh=None):
        path = _norm(path)
        with self.lock:
            st = self.staged.get(path)
            if st is not None:
                return self._staged_attrs(st)
        rec = self._resolve(path)
        if rec is None:
            raise _err(errno.ENOENT)
        return self._rec_attrs(rec)

    def readdir(self, path, fh):
        path = _norm(path)
        folder = self._dir(path)
        entries = {c.name: self._rec_attrs(c) for c in self.db.children(folder.id)}
        with self.lock:
            for p, st in self.staged.items():
                parent, name = _split(p)
                if parent == path:
                    entries[name] = self._staged_attrs(st)
        return [".", ".."] + [(name, attrs, 0) for name, attrs in entries.items()]

    def access(self, path, amode):
        return 0

    def open(self, path, flags):
        path = _norm(path)
        self.getattr(path)
        fh = next(self._fh)
        if flags & _O_ACCMODE == os.O_RDONLY:
            self.handles[fh] = None
            return fh
        with self.lock:
            st = self._entry(path)
            st.opens += 1
            if flags & os.O_TRUNC:
                self._materialize(st, truncate=True)
                st.dirty = True
            self.handles[fh] = st
        return fh

    def create(self, path, mode, fi=None):
        path = _norm(path)
        parent, name = _split(path)
        if name.lower() in _IGNORED:
            raise _err(errno.EACCES)
        self._dir(parent)
        with self.lock:
            st = self._entry(path)
            st.opens += 1
            self._materialize(st, truncate=True)
            st.dirty = True
            st.mtime = time.time()
            fh = next(self._fh)
            self.handles[fh] = st
        return fh

    def read(self, path, size, offset, fh):
        path = _norm(path)
        with self.lock:
            st = self.staged.get(path)
            if st is not None and st.fobj is not None:
                st.fobj.flush()
            src = st.source() if st else None
        if src is not None:
            try:
                with open(src, "rb") as f:
                    f.seek(offset)
                    return f.read(size)
            except FileNotFoundError:
                pass
        rec = self._resolve(path)
        if rec is None:
            raise _err(errno.ENOENT)
        if rec.is_dir:
            raise _err(errno.EISDIR)
        try:
            return self.engine.run_sync(self.engine.read_bytes(rec, offset, size), timeout=600)
        except Exception as e:
            log.warning("read %s @%d failed: %s", path, offset, e)
            raise _err(errno.EIO)

    def write(self, path, data, offset, fh):
        path = _norm(path)
        with self.lock:
            st = self.handles.get(fh) or self._entry(path)
            self._materialize(st)
            st.fobj.seek(offset)
            st.fobj.write(data)
            st.dirty = True
            st.mtime = time.time()
        return len(data)

    def truncate(self, path, length, fh=None):
        path = _norm(path)
        with self.lock:
            st = (self.handles.get(fh) if fh else None) or self.staged.get(path)
            if st is None:
                if self._resolve(path) is None:
                    raise _err(errno.ENOENT)
                st = self._entry(path)
            self._materialize(st, truncate=length == 0)
            st.fobj.truncate(length)
            st.dirty = True
            st.mtime = time.time()
            if st.opens <= 0:
                self._close(st)
                if not st.local_only:
                    self._schedule(st)
        return 0

    def flush(self, path, fh):
        st = self.handles.get(fh)
        if st is not None and st.fobj is not None:
            with self.lock:
                if st.fobj is not None:
                    st.fobj.flush()
        return 0

    def fsync(self, path, datasync, fh):
        return self.flush(path, fh)

    def release(self, path, fh):
        st = self.handles.pop(fh, None)
        if st is None:
            return 0
        with self.lock:
            st.opens -= 1
            if st.opens > 0:
                return 0
            self._close(st)
            if st.deleted or (st.local_only and st.dirty):
                return 0
            if st.dirty:
                self._schedule(st)
            elif not st.uploading:
                self._discard(st.local)
                st.local = None
                if self.staged.get(st.path) is st:
                    del self.staged[st.path]
        return 0

    def _schedule(self, st: Staged) -> None:
        if st.uploading:
            st.pending = True
            return
        src = st.local
        if src is None:
            return
        st.local = None
        st.uploading_src = src
        st.dirty = False
        st.uploading = True
        self.engine.submit(self._upload(st, src))

    async def _upload(self, st: Staged, src: Path) -> None:
        path = st.path
        parent_path, name = _split(path)
        job = self.engine.new_job("upload", name, os.path.getsize(src), source="Drive")
        rec = None
        try:
            parent = self._resolve(parent_path)
            if parent is None or not parent.is_dir:
                raise FileNotFoundError(f"Folder {parent_path} no longer exists")
            rec = await self.engine.store_file(parent.id, name, src, job, replace=True, origin="drive",
                                               file_id=st.resume_id)
            st.resume_id = None
        except BaseException as e:
            log.warning("Upload of %s failed: %s", path, e)
            pending = job.pending_file_id
            st.resume_id = pending if pending is not None and self.db.pending_upload(pending) else None
            if not job.finished:
                self.engine._finish(job, "failed", str(e))
            if isinstance(e, asyncio.CancelledError):
                return
        await asyncio.to_thread(self._after_upload, st, path, src, rec)

    def _after_upload(self, st: Staged, path: str, src: Path, rec: Optional[FileRecord]) -> None:
        retry = False
        with self.lock:
            st.uploading = False
            st.uploading_src = None
            if rec is not None:
                if st.deleted:
                    self.db.trash(rec.id)
                elif self.db.path_of(rec.id) != st.path:
                    self._move_record(rec, st.path)
                self._discard(src)
            elif st.deleted:
                self._discard(src)
            elif st.local is None:
                st.local = src
                st.dirty = True
                retry = True
            else:
                self._discard(src)
            if st.pending or retry:
                st.pending = False
                if st.dirty and st.opens <= 0 and not st.deleted:
                    if retry:
                        timer = threading.Timer(30, self._retry, (st,))
                        timer.daemon = True
                        timer.start()
                    else:
                        self._schedule(st)
            if not st.uploading and st.local is None and st.opens <= 0 and self.staged.get(st.path) is st:
                del self.staged[st.path]

    def _retry(self, st: Staged) -> None:
        with self.lock:
            if st.dirty and st.opens <= 0 and not st.deleted and not st.uploading:
                self._schedule(st)

    def _move_record(self, rec: FileRecord, new_path: str) -> None:
        parent_path, name = _split(new_path)
        parent = self._resolve(parent_path)
        if parent is None:
            return
        existing = self.db.child_by_name(parent.id, name)
        if existing is not None and existing.id != rec.id:
            self.db.trash(existing.id)
        self.db.move(rec.id, parent.id, name)

    def unlink(self, path):
        path = _norm(path)
        with self.lock:
            st = self.staged.pop(path, None)
            rec = self._resolve(path)
            if st is None and rec is None:
                raise _err(errno.ENOENT)
            if rec is not None and rec.is_dir:
                raise _err(errno.EISDIR)
            if st is not None:
                st.deleted = True
                self._close(st)
                self._discard(st.local)
                st.local = None
            if rec is not None:
                self.db.trash(rec.id)
        return 0

    def mkdir(self, path, mode):
        parent_path, name = _split(path)
        parent = self._dir(parent_path)
        try:
            self.db.mkdir(parent.id, name)
        except NameConflict:
            raise _err(errno.EEXIST)
        except ValueError:
            raise _err(errno.EINVAL)
        return 0

    def rmdir(self, path):
        path = _norm(path)
        rec = self._dir(path)
        if rec.parent_id is None:
            raise _err(errno.EACCES)
        with self.lock:
            if self.db.children(rec.id) or any(p.startswith(path + "/") for p in self.staged):
                raise _err(errno.ENOTEMPTY)
            self.db.trash(rec.id)
        return 0

    def rename(self, old, new):
        old, new = _norm(old), _norm(new)
        if old == new:
            return 0
        new_parent_path, new_name = _split(new)
        if new_name.lower() in _IGNORED:
            raise _err(errno.EACCES)
        with self.lock:
            st = self.staged.get(old)
            rec = self._resolve(old)
            if st is None and rec is None:
                raise _err(errno.ENOENT)
            new_parent = self._dir(new_parent_path)
            if rec is not None and rec.is_dir and (new + "/").startswith(old + "/"):
                raise _err(errno.EINVAL)
            dst_rec = self._resolve(new)
            if dst_rec is not None:
                if dst_rec.is_dir and self.db.children(dst_rec.id):
                    raise _err(errno.ENOTEMPTY)
                self.db.trash(dst_rec.id)
            dst_st = self.staged.pop(new, None)
            if dst_st is not None and dst_st is not st:
                dst_st.deleted = True
                self._close(dst_st)
                self._discard(dst_st.local)
                dst_st.local = None
            if rec is not None:
                try:
                    self.db.move(rec.id, new_parent.id, new_name)
                except NameConflict:
                    raise _err(errno.EEXIST)
                except ValueError:
                    raise _err(errno.EINVAL)
            moves = [(p, s) for p, s in self.staged.items() if p == old or p.startswith(old + "/")]
            for p, s in moves:
                del self.staged[p]
                s.path = new + p[len(old):]
                self.staged[s.path] = s
                for local in (s.local, s.uploading_src):
                    if local is not None:
                        self._sidecar(local, s.path)
                was_local, s.local_only = s.local_only, _local_only(s.path)
                if was_local and not s.local_only and s.dirty and s.opens <= 0 and s.local is not None:
                    self._close(s)
                    self._schedule(s)
        return 0

    def utimens(self, path, times=None):
        return 0

    def chmod(self, path, mode):
        return 0

    def chown(self, path, uid, gid):
        return 0

    def recover(self) -> int:
        """Re-queues writes that were staged but not uploaded when TDrive last closed."""
        count = 0
        with self.lock:
            for meta in self.staging.glob("*.json"):
                data = meta.with_suffix(".bin")
                try:
                    path = json.loads(meta.read_text("utf-8"))["path"]
                except (OSError, ValueError, KeyError):
                    continue
                if not data.exists() or _local_only(path):
                    self._discard(data)
                    continue
                st = Staged(path, local=data)
                st.dirty = True
                pending = self.db.pending_by_source(str(data))
                st.resume_id = pending.file_id if pending is not None else None
                self.staged[path] = st
                self._schedule(st)
                count += 1
        return count

    def busy(self) -> int:
        with self.lock:
            return sum(1 for s in self.staged.values() if s.uploading or (s.dirty and not s.local_only) or s.opens > 0)



def winfsp_status() -> Optional[str]:
    """None when the local disk mount can be used, otherwise a human readable reason."""
    if sys.platform != "win32":
        return "The local disk mount is only available on Windows"
    from .winfsp import winfsp_dll

    return None if winfsp_dll() else "WinFsp is not installed"


class DriveMount:
    def __init__(self, engine: Engine, letter: str = "T:", volume_name: str = "TDrive"):
        self.engine = engine
        self.letter = letter
        self.volume_name = volume_name
        self.fs: Optional[TDriveFS] = None
        self.native = None
        self.error = ""

    @property
    def running(self) -> bool:
        return bool(self.native and self.native.running)

    def start(self) -> bool:
        reason = winfsp_status()
        if reason:
            self.error = reason
            return False
        if self.running:
            return True
        from .winfsp import NativeDrive

        self.error = ""
        quota = max(1, self.engine.settings.quota_gb) * 1024 ** 3
        self.fs = TDriveFS(self.engine, self.engine.base / "staging", quota)
        recovered = self.fs.recover()
        if recovered:
            log.info("Re-queued %d unfinished drive uploads", recovered)
        self.native = NativeDrive(self.fs, self.letter, self.volume_name)
        try:
            self.native.start()
        except OSError as e:
            self.error = str(e)
            self.native = None
            return False
        if self._announce not in self.engine.import_listeners:
            self.engine.import_listeners.append(self._announce)
        return True

    def _announce(self, folders: list[str]) -> None:
        """Tells File Explorer that folders changed so files added from the phone show up without pressing F5."""
        if sys.platform != "win32" or not self.running:
            return
        import ctypes

        shcne_updatedir, shcnf_pathw = 0x00001000, 0x0005
        paths = {"/"}
        for folder in folders:
            parts = [p for p in folder.split("/") if p]
            for i in range(len(parts) + 1):
                paths.add("/" + "/".join(parts[:i]))
        for path in sorted(paths, key=len, reverse=True):
            target = self.letter + "\\" + path.strip("/").replace("/", "\\")
            try:
                ctypes.windll.shell32.SHChangeNotifyW(shcne_updatedir, shcnf_pathw, ctypes.c_wchar_p(target), None)
            except Exception:
                log.debug("Explorer refresh signal failed for %s", target)

    def stop(self) -> None:
        if self.native:
            self.native.stop()
        self.native = None

    def busy(self) -> int:
        return self.fs.busy() if self.fs else 0

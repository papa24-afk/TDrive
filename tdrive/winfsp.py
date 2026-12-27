"""ctypes bindings for the WinFsp native API, with named stream support, driving a TDriveFS."""

import ctypes as C
import errno
import itertools
import logging
import os
import sys
import threading
import time
import zlib
from pathlib import Path
from typing import Optional

log = logging.getLogger("tdrive.winfsp")

STATUS_SUCCESS = 0
STATUS_BUFFER_OVERFLOW = 0x80000005
STATUS_NOT_IMPLEMENTED = 0xC0000002
STATUS_INVALID_PARAMETER = 0xC000000D
STATUS_END_OF_FILE = 0xC0000011
STATUS_ACCESS_DENIED = 0xC0000022
STATUS_OBJECT_NAME_INVALID = 0xC0000033
STATUS_OBJECT_NAME_NOT_FOUND = 0xC0000034
STATUS_OBJECT_NAME_COLLISION = 0xC0000035
STATUS_OBJECT_PATH_NOT_FOUND = 0xC000003A
STATUS_FILE_IS_A_DIRECTORY = 0xC00000BA
STATUS_UNEXPECTED_IO_ERROR = 0xC00000E9
STATUS_DIRECTORY_NOT_EMPTY = 0xC0000101
STATUS_NOT_A_DIRECTORY = 0xC0000103

_ERRNO_STATUS = {
    errno.ENOENT: STATUS_OBJECT_NAME_NOT_FOUND, errno.EEXIST: STATUS_OBJECT_NAME_COLLISION,
    errno.ENOTEMPTY: STATUS_DIRECTORY_NOT_EMPTY, errno.EACCES: STATUS_ACCESS_DENIED,
    errno.EISDIR: STATUS_FILE_IS_A_DIRECTORY, errno.ENOTDIR: STATUS_NOT_A_DIRECTORY,
    errno.EINVAL: STATUS_INVALID_PARAMETER, errno.EIO: STATUS_UNEXPECTED_IO_ERROR,
    errno.ENOSYS: STATUS_NOT_IMPLEMENTED,
}

FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_ARCHIVE = 0x20
FILE_DIRECTORY_FILE = 0x1
FILE_WRITE_DATA = 0x2
FILE_APPEND_DATA = 0x4
CLEANUP_DELETE = 0x01
_EPOCH_DELTA = 116444736000000000
_SDDL = "O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;WD)"
_MAX_STREAM = 1 << 20


def _signed(status: int) -> int:
    return status - (1 << 32) if status >= 1 << 31 else status


def _filetime(ns: int) -> int:
    return ns // 100 + _EPOCH_DELTA


class FILE_INFO(C.Structure):
    _fields_ = [("FileAttributes", C.c_uint32), ("ReparseTag", C.c_uint32), ("AllocationSize", C.c_uint64),
                ("FileSize", C.c_uint64), ("CreationTime", C.c_uint64), ("LastAccessTime", C.c_uint64),
                ("LastWriteTime", C.c_uint64), ("ChangeTime", C.c_uint64), ("IndexNumber", C.c_uint64),
                ("HardLinks", C.c_uint32), ("EaSize", C.c_uint32)]


class VOLUME_INFO(C.Structure):
    _fields_ = [("TotalSize", C.c_uint64), ("FreeSize", C.c_uint64), ("VolumeLabelLength", C.c_uint16),
                ("VolumeLabel", C.c_wchar * 32)]


class DIR_INFO(C.Structure):
    _fields_ = [("Size", C.c_uint16), ("FileInfo", FILE_INFO), ("Padding", C.c_uint8 * 24)]


class STREAM_INFO(C.Structure):
    _fields_ = [("Size", C.c_uint16), ("StreamSize", C.c_uint64), ("StreamAllocationSize", C.c_uint64)]


_V0_BITS = ["CaseSensitiveSearch", "CasePreservedNames", "UnicodeOnDisk", "PersistentAcls", "ReparsePoints",
            "ReparsePointsAccessCheck", "NamedStreams", "HardLinks", "ExtendedAttributes", "ReadOnlyVolume",
            "PostCleanupWhenModifiedOnly", "PassQueryDirectoryPattern", "AlwaysUseDoubleBuffering",
            "PassQueryDirectoryFileName", "FlushAndPurgeOnCleanup", "DeviceControl",
            "UmFileContextIsUserContext2", "UmFileContextIsFullContext", "UmNoReparsePointsDirCheck"]


class VOLUME_PARAMS(C.Structure):
    _fields_ = ([("Version", C.c_uint16), ("SectorSize", C.c_uint16), ("SectorsPerAllocationUnit", C.c_uint16),
                 ("MaxComponentLength", C.c_uint16), ("VolumeCreationTime", C.c_uint64),
                 ("VolumeSerialNumber", C.c_uint32), ("TransactTimeout", C.c_uint32), ("IrpTimeout", C.c_uint32),
                 ("IrpCapacity", C.c_uint32), ("FileInfoTimeout", C.c_uint32)]
                + [(name, C.c_uint32, 1) for name in _V0_BITS]
                + [("UmReservedFlags", C.c_uint32, 5), ("AllowOpenInKernelMode", C.c_uint32, 1),
                   ("CasePreservedExtendedAttributes", C.c_uint32, 1), ("WslFeatures", C.c_uint32, 1),
                   ("DirectoryMarkerAsNextOffset", C.c_uint32, 1), ("RejectIrpPriorToTransact0", C.c_uint32, 1),
                   ("SupportsPosixUnlinkRename", C.c_uint32, 1), ("PostDispositionWhenNecessaryOnly", C.c_uint32, 1),
                   ("KmReservedFlags", C.c_uint32, 1),
                   ("Prefix", C.c_wchar * 192), ("FileSystemName", C.c_wchar * 16),
                   ("VolumeInfoTimeoutValid", C.c_uint32, 1), ("DirInfoTimeoutValid", C.c_uint32, 1),
                   ("SecurityTimeoutValid", C.c_uint32, 1), ("StreamInfoTimeoutValid", C.c_uint32, 1),
                   ("EaTimeoutValid", C.c_uint32, 1), ("KmAdditionalReservedFlags", C.c_uint32, 27),
                   ("VolumeInfoTimeout", C.c_uint32), ("DirInfoTimeout", C.c_uint32),
                   ("SecurityTimeout", C.c_uint32), ("StreamInfoTimeout", C.c_uint32), ("EaTimeout", C.c_uint32),
                   ("FsextControlCode", C.c_uint32), ("Reserved32", C.c_uint32 * 1),
                   ("Reserved64", C.c_uint64 * 2)])


assert C.sizeof(FILE_INFO) == 72 and C.sizeof(VOLUME_INFO) == 88 and C.sizeof(DIR_INFO) == 104
assert C.sizeof(STREAM_INFO) == 24 and C.sizeof(VOLUME_PARAMS) == 504

NTSTATUS = C.c_long
P = C.c_void_p
PFI = C.POINTER(FILE_INFO)
PUL = C.POINTER(C.c_ulong)
PSZ = C.POINTER(C.c_size_t)
B = C.c_ubyte
U32 = C.c_uint32
U64 = C.c_uint64
W = C.c_wchar_p
F = C.CFUNCTYPE

_PROTOS = {
    0: ("get_volume_info", F(NTSTATUS, P, C.POINTER(VOLUME_INFO))),
    1: ("set_volume_label", F(NTSTATUS, P, W, C.POINTER(VOLUME_INFO))),
    2: ("get_security_by_name", F(NTSTATUS, P, W, C.POINTER(U32), P, PSZ)),
    3: ("create", F(NTSTATUS, P, W, U32, U32, U32, P, U64, C.POINTER(P), PFI)),
    4: ("open", F(NTSTATUS, P, W, U32, U32, C.POINTER(P), PFI)),
    5: ("overwrite", F(NTSTATUS, P, P, U32, B, U64, PFI)),
    6: ("cleanup", F(None, P, P, W, C.c_ulong)),
    7: ("close", F(None, P, P)),
    8: ("read", F(NTSTATUS, P, P, P, U64, C.c_ulong, PUL)),
    9: ("write", F(NTSTATUS, P, P, P, U64, C.c_ulong, B, B, PUL, PFI)),
    10: ("flush", F(NTSTATUS, P, P, PFI)),
    11: ("get_file_info", F(NTSTATUS, P, P, PFI)),
    12: ("set_basic_info", F(NTSTATUS, P, P, U32, U64, U64, U64, U64, PFI)),
    13: ("set_file_size", F(NTSTATUS, P, P, U64, B, PFI)),
    14: ("can_delete", F(NTSTATUS, P, P, W)),
    15: ("rename", F(NTSTATUS, P, P, W, W, B)),
    16: ("get_security", F(NTSTATUS, P, P, P, PSZ)),
    17: ("set_security", F(NTSTATUS, P, P, U32, P)),
    18: ("read_directory", F(NTSTATUS, P, P, W, W, P, C.c_ulong, PUL)),
    23: ("get_stream_info", F(NTSTATUS, P, P, P, C.c_ulong, PUL)),
}


def winfsp_dll() -> Optional[Path]:
    if sys.platform != "win32":
        return None
    import winreg

    for key in (r"SOFTWARE\WOW6432Node\WinFsp", r"SOFTWARE\WinFsp"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                install_dir = winreg.QueryValueEx(k, "InstallDir")[0]
        except OSError:
            continue
        dll = Path(install_dir) / "bin" / ("winfsp-x64.dll" if sys.maxsize > 2 ** 32 else "winfsp-x86.dll")
        if dll.exists():
            return dll
    return None


def split_stream(name: str) -> tuple[str, Optional[str]]:
    head, sep, last = name.rpartition("\\")
    if ":" not in last:
        return name, None
    base, _, stream = last.partition(":")
    if stream.upper().endswith(":$DATA"):
        stream = stream[:-6]
    if stream in ("", "$DATA"):
        stream = None
    return head + sep + base, stream


class _Ctx:
    __slots__ = ("path", "stream", "fh", "writable", "is_dir")

    def __init__(self, path: str, stream: Optional[str], fh: Optional[int], writable: bool, is_dir: bool):
        self.path = path
        self.stream = stream
        self.fh = fh
        self.writable = writable
        self.is_dir = is_dir


class NativeDrive:
    """Mounts a TDriveFS through the WinFsp native API. Named streams are kept in memory for the session."""

    def __init__(self, fs, letter: str, label: str = "TDrive"):
        self.fs = fs
        self.letter = letter
        self.label = label
        self.ctxs: dict[int, _Ctx] = {}
        self.streams: dict[str, dict[str, bytearray]] = {}
        self.lock = threading.RLock()
        self._ids = itertools.count(1)
        self._dll = None
        self._handle = C.c_void_p()
        self._callbacks = []
        self._iface = (C.c_void_p * 64)()
        self._params = VOLUME_PARAMS()
        self._sd = None
        self._sd_len = 0
        self.running = False

    def _security(self) -> None:
        advapi = C.WinDLL("advapi32")
        psd = C.c_void_p()
        size = C.c_ulong()
        if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(C.c_wchar_p(_SDDL), 1, C.byref(psd),
                                                                           C.byref(size)):
            raise OSError("Could not build a security descriptor")
        self._sd = C.string_at(psd, size.value)
        self._sd_len = size.value
        C.WinDLL("kernel32").LocalFree(psd)

    def start(self) -> None:
        dll_path = winfsp_dll()
        if dll_path is None:
            raise OSError("WinFsp is not installed")
        self._dll = dll = C.WinDLL(str(dll_path))
        dll.FspFileSystemCreate.argtypes = [C.c_wchar_p, C.POINTER(VOLUME_PARAMS), C.c_void_p, C.POINTER(C.c_void_p)]
        dll.FspFileSystemCreate.restype = NTSTATUS
        dll.FspFileSystemSetMountPoint.argtypes = [C.c_void_p, C.c_wchar_p]
        dll.FspFileSystemSetMountPoint.restype = NTSTATUS
        dll.FspFileSystemStartDispatcher.argtypes = [C.c_void_p, C.c_ulong]
        dll.FspFileSystemStartDispatcher.restype = NTSTATUS
        dll.FspFileSystemStopDispatcher.argtypes = [C.c_void_p]
        dll.FspFileSystemStopDispatcher.restype = None
        dll.FspFileSystemDelete.argtypes = [C.c_void_p]
        dll.FspFileSystemDelete.restype = None
        for fn in (dll.FspFileSystemAddDirInfo, dll.FspFileSystemAddStreamInfo):
            fn.argtypes = [C.c_void_p, C.c_void_p, C.c_ulong, PUL]
            fn.restype = C.c_ubyte
        self._security()
        for index, (name, proto) in _PROTOS.items():
            cb = proto(self._wrap(getattr(self, "_" + name), proto._restype_ is None))
            self._callbacks.append(cb)
            self._iface[index] = C.cast(cb, C.c_void_p).value
        p = self._params
        p.Version = C.sizeof(VOLUME_PARAMS)
        p.SectorSize = 4096
        p.SectorsPerAllocationUnit = 1
        p.MaxComponentLength = 255
        p.VolumeCreationTime = _filetime(time.time_ns())
        p.VolumeSerialNumber = zlib.crc32(self.label.encode()) & 0xFFFFFFFF
        p.FileInfoTimeout = 1000
        p.CaseSensitiveSearch = 1
        p.CasePreservedNames = 1
        p.UnicodeOnDisk = 1
        p.PersistentAcls = 1
        p.NamedStreams = 1
        p.PostCleanupWhenModifiedOnly = 1
        p.FlushAndPurgeOnCleanup = 1
        p.UmFileContextIsUserContext2 = 1
        p.FileSystemName = self.label
        status = dll.FspFileSystemCreate("WinFsp.Disk", C.byref(p), C.addressof(self._iface), C.byref(self._handle))
        if status != 0:
            raise OSError(f"FspFileSystemCreate failed (0x{status & 0xFFFFFFFF:08X})")
        status = dll.FspFileSystemSetMountPoint(self._handle, self.letter)
        if status != 0:
            dll.FspFileSystemDelete(self._handle)
            raise OSError(f"Could not mount {self.letter} (0x{status & 0xFFFFFFFF:08X}); is the letter in use?")
        status = dll.FspFileSystemStartDispatcher(self._handle, 0)
        if status != 0:
            dll.FspFileSystemDelete(self._handle)
            raise OSError(f"Could not start the WinFsp dispatcher (0x{status & 0xFFFFFFFF:08X})")
        self.running = True

    def stop(self) -> None:
        if self.running and self._dll:
            self._dll.FspFileSystemStopDispatcher(self._handle)
            self._dll.FspFileSystemDelete(self._handle)
        self.running = False

    def _wrap(self, fn, void: bool):
        def call(*args):
            try:
                result = fn(*args)
                return None if void else _signed(result or STATUS_SUCCESS)
            except OSError as e:
                if not void:
                    return _signed(_ERRNO_STATUS.get(e.errno, STATUS_UNEXPECTED_IO_ERROR))
            except Exception:
                log.exception("WinFsp callback %s failed", fn.__name__)
                if not void:
                    return _signed(STATUS_UNEXPECTED_IO_ERROR)
            return None
        return call

    def _posix(self, path: str) -> str:
        return path.replace("\\", "/") or "/"

    def _ctx(self, value) -> _Ctx:
        ctx = self.ctxs.get(value or 0)
        if ctx is None:
            raise OSError(errno.EINVAL, "unknown file context")
        return ctx

    def _new_ctx(self, ctx: _Ctx, pctx) -> None:
        with self.lock:
            cid = next(self._ids)
            self.ctxs[cid] = ctx
        pctx[0] = cid

    def _attrs(self, path: str) -> dict:
        return self.fs.getattr(path)

    def _fill(self, fi, path: str, stream: Optional[str] = None) -> None:
        st = self._attrs(path)
        is_dir = bool(st["st_mode"] & 0o040000)
        size = st["st_size"]
        if stream is not None:
            size = len(self.streams.get(path, {}).get(stream, b""))
        info = fi[0] if hasattr(fi, "__getitem__") else fi
        info.FileAttributes = FILE_ATTRIBUTE_DIRECTORY if is_dir else FILE_ATTRIBUTE_ARCHIVE
        info.ReparseTag = 0
        info.FileSize = size
        info.AllocationSize = (size + 4095) // 4096 * 4096
        info.CreationTime = _filetime(st["st_ctime"])
        info.LastAccessTime = _filetime(st["st_atime"])
        info.LastWriteTime = _filetime(st["st_mtime"])
        info.ChangeTime = _filetime(st["st_mtime"])
        info.IndexNumber = zlib.crc32(path.encode("utf-8"))
        info.HardLinks = 0
        info.EaSize = 0

    def _exists(self, path: str) -> bool:
        try:
            self._attrs(path)
            return True
        except OSError:
            return False

    def _copy_sd(self, psd, psize) -> int:
        if psize:
            if psize[0] < self._sd_len:
                psize[0] = self._sd_len
                return STATUS_BUFFER_OVERFLOW
            psize[0] = self._sd_len
            if psd:
                C.memmove(psd, self._sd, self._sd_len)
        return STATUS_SUCCESS

    def _ensure_writable(self, ctx: _Ctx) -> None:
        if ctx.stream is not None or ctx.is_dir or ctx.writable:
            return
        old = ctx.fh
        ctx.fh = self.fs.open(ctx.path, os.O_RDWR)
        ctx.writable = True
        if old is not None:
            self.fs.release(ctx.path, old)

    def _get_volume_info(self, fsp, vi):
        used, _ = self.fs.db.usage()
        total = max(1, self.fs.engine.settings.quota_gb) * 1024 ** 3
        vi[0].TotalSize = total
        vi[0].FreeSize = max(0, total - used)
        vi[0].VolumeLabel = self.label
        vi[0].VolumeLabelLength = len(self.label) * 2

    def _set_volume_label(self, fsp, label, vi):
        self._get_volume_info(fsp, vi)

    def _get_security_by_name(self, fsp, name, pattr, psd, psize):
        path, stream = split_stream(name)
        posix = self._posix(path)
        try:
            st = self._attrs(posix)
        except OSError:
            parent = posix.rsplit("/", 1)[0] or "/"
            return STATUS_OBJECT_NAME_NOT_FOUND if self._exists(parent) else STATUS_OBJECT_PATH_NOT_FOUND
        if stream is not None:
            with self.lock:
                if stream not in self.streams.get(posix, {}):
                    return STATUS_OBJECT_NAME_NOT_FOUND
        if pattr:
            pattr[0] = FILE_ATTRIBUTE_DIRECTORY if st["st_mode"] & 0o040000 else FILE_ATTRIBUTE_ARCHIVE
        return self._copy_sd(psd, psize)

    def _create(self, fsp, name, options, access, attributes, sd, alloc, pctx, fi):
        path, stream = split_stream(name)
        posix = self._posix(path)
        if stream is not None:
            if not self._exists(posix):
                return STATUS_OBJECT_NAME_NOT_FOUND
            with self.lock:
                self.streams.setdefault(posix, {})[stream] = bytearray()
            self._new_ctx(_Ctx(posix, stream, None, True, False), pctx)
        elif options & FILE_DIRECTORY_FILE:
            self.fs.mkdir(posix, 0o777)
            self._new_ctx(_Ctx(posix, None, None, False, True), pctx)
        else:
            fh = self.fs.create(posix, 0o666)
            self._new_ctx(_Ctx(posix, None, fh, True, False), pctx)
        self._fill(fi, posix, stream)

    def _open(self, fsp, name, options, access, pctx, fi):
        path, stream = split_stream(name)
        posix = self._posix(path)
        st = self._attrs(posix)
        is_dir = bool(st["st_mode"] & 0o040000)
        if stream is not None:
            with self.lock:
                if stream not in self.streams.get(posix, {}):
                    return STATUS_OBJECT_NAME_NOT_FOUND
            self._new_ctx(_Ctx(posix, stream, None, True, False), pctx)
        elif is_dir:
            self._new_ctx(_Ctx(posix, None, None, False, True), pctx)
        else:
            writable = bool(access & (FILE_WRITE_DATA | FILE_APPEND_DATA))
            fh = self.fs.open(posix, os.O_RDWR if writable else os.O_RDONLY)
            self._new_ctx(_Ctx(posix, None, fh, writable, False), pctx)
        self._fill(fi, posix, stream)

    def _overwrite(self, fsp, cid, attributes, replace, alloc, fi):
        ctx = self._ctx(cid)
        if ctx.stream is not None:
            with self.lock:
                self.streams.setdefault(ctx.path, {})[ctx.stream] = bytearray()
        else:
            self._ensure_writable(ctx)
            self.fs.truncate(ctx.path, 0, ctx.fh)
        self._fill(fi, ctx.path, ctx.stream)

    def _cleanup(self, fsp, cid, name, flags):
        ctx = self.ctxs.get(cid or 0)
        if ctx is None or not flags & CLEANUP_DELETE:
            return
        if ctx.stream is not None:
            with self.lock:
                self.streams.get(ctx.path, {}).pop(ctx.stream, None)
        elif ctx.is_dir:
            self.fs.rmdir(ctx.path)
        else:
            self.fs.unlink(ctx.path)
            with self.lock:
                self.streams.pop(ctx.path, None)

    def _close(self, fsp, cid):
        with self.lock:
            ctx = self.ctxs.pop(cid or 0, None)
        if ctx is not None and ctx.fh is not None:
            self.fs.release(ctx.path, ctx.fh)

    def _read(self, fsp, cid, buf, offset, length, pbytes):
        ctx = self._ctx(cid)
        if ctx.stream is not None:
            with self.lock:
                data = bytes(self.streams.get(ctx.path, {}).get(ctx.stream, b"")[offset:offset + length])
            size = offset + len(data)
        else:
            data = self.fs.read(ctx.path, length, offset, ctx.fh)
        if not data and length:
            pbytes[0] = 0
            return STATUS_END_OF_FILE
        C.memmove(buf, data, len(data))
        pbytes[0] = len(data)

    def _write(self, fsp, cid, buf, offset, length, to_end, constrained, pbytes, fi):
        ctx = self._ctx(cid)
        if ctx.stream is not None:
            with self.lock:
                stream = self.streams.setdefault(ctx.path, {}).setdefault(ctx.stream, bytearray())
                if to_end:
                    offset = len(stream)
                if constrained:
                    length = max(0, min(length, len(stream) - offset))
                if offset + length > _MAX_STREAM:
                    return STATUS_ACCESS_DENIED
                data = C.string_at(buf, length)
                if len(stream) < offset:
                    stream.extend(b"\0" * (offset - len(stream)))
                stream[offset:offset + length] = data
        else:
            self._ensure_writable(ctx)
            size = self._attrs(ctx.path)["st_size"]
            if to_end:
                offset = size
            if constrained:
                length = max(0, min(length, size - offset))
            if length:
                self.fs.write(ctx.path, C.string_at(buf, length), offset, ctx.fh)
        pbytes[0] = length
        self._fill(fi, ctx.path, ctx.stream)

    def _flush(self, fsp, cid, fi):
        if not cid:
            return
        ctx = self._ctx(cid)
        if ctx.fh is not None:
            self.fs.flush(ctx.path, ctx.fh)
        self._fill(fi, ctx.path, ctx.stream)

    def _get_file_info(self, fsp, cid, fi):
        ctx = self._ctx(cid)
        self._fill(fi, ctx.path, ctx.stream)

    def _set_basic_info(self, fsp, cid, attributes, ctime, atime, wtime, chtime, fi):
        ctx = self._ctx(cid)
        self._fill(fi, ctx.path, ctx.stream)

    def _set_file_size(self, fsp, cid, size, alloc_only, fi):
        ctx = self._ctx(cid)
        if ctx.stream is not None:
            with self.lock:
                stream = self.streams.setdefault(ctx.path, {}).setdefault(ctx.stream, bytearray())
                if not alloc_only or size < len(stream):
                    if size > _MAX_STREAM:
                        return STATUS_ACCESS_DENIED
                    del stream[size:]
                    stream.extend(b"\0" * (size - len(stream)))
        else:
            current = self._attrs(ctx.path)["st_size"]
            if not alloc_only or size < current:
                self._ensure_writable(ctx)
                self.fs.truncate(ctx.path, size, ctx.fh)
        self._fill(fi, ctx.path, ctx.stream)

    def _can_delete(self, fsp, cid, name):
        ctx = self._ctx(cid)
        if ctx.is_dir and ctx.stream is None:
            if ctx.path == "/":
                return STATUS_ACCESS_DENIED
            if len(self.fs.readdir(ctx.path, 0)) > 2:
                return STATUS_DIRECTORY_NOT_EMPTY

    def _rename(self, fsp, cid, name, new_name, replace):
        ctx = self._ctx(cid)
        if ctx.stream is not None or split_stream(new_name)[1] is not None:
            return STATUS_INVALID_PARAMETER
        old, new = self._posix(split_stream(name)[0]), self._posix(new_name)
        if self._exists(new) and old != new:
            if not replace:
                return STATUS_OBJECT_NAME_COLLISION
            if self._attrs(new)["st_mode"] & 0o040000:
                return STATUS_ACCESS_DENIED
        self.fs.rename(old, new)
        with self.lock:
            for c in self.ctxs.values():
                if c.path == old or c.path.startswith(old + "/"):
                    c.path = new + c.path[len(old):]
            for p in [p for p in self.streams if p == old or p.startswith(old + "/")]:
                self.streams[new + p[len(old):]] = self.streams.pop(p)

    def _get_security(self, fsp, cid, psd, psize):
        return self._copy_sd(psd, psize)

    def _set_security(self, fsp, cid, info, sd):
        return STATUS_SUCCESS

    def _add_dir(self, name: str, attrs: dict, buf, length, pbytes) -> bool:
        encoded = name.encode("utf-16-le")
        raw = (C.c_ubyte * (C.sizeof(DIR_INFO) + len(encoded)))()
        di = DIR_INFO.from_buffer(raw)
        di.Size = C.sizeof(raw)
        is_dir = bool(attrs["st_mode"] & 0o040000)
        size = attrs["st_size"]
        di.FileInfo.FileAttributes = FILE_ATTRIBUTE_DIRECTORY if is_dir else FILE_ATTRIBUTE_ARCHIVE
        di.FileInfo.FileSize = size
        di.FileInfo.AllocationSize = (size + 4095) // 4096 * 4096
        di.FileInfo.CreationTime = _filetime(attrs["st_ctime"])
        di.FileInfo.LastAccessTime = _filetime(attrs["st_atime"])
        di.FileInfo.LastWriteTime = _filetime(attrs["st_mtime"])
        di.FileInfo.ChangeTime = _filetime(attrs["st_mtime"])
        C.memmove(C.addressof(raw) + C.sizeof(DIR_INFO), encoded, len(encoded))
        return bool(self._dll.FspFileSystemAddDirInfo(C.addressof(raw), buf, length, pbytes))

    def _read_directory(self, fsp, cid, pattern, marker, buf, length, pbytes):
        ctx = self._ctx(cid)
        entries = sorted((e for e in self.fs.readdir(ctx.path, 0) if isinstance(e, tuple)), key=lambda e: e[0])
        if ctx.path != "/":
            here = self._attrs(ctx.path)
            parent = self._attrs(ctx.path.rsplit("/", 1)[0] or "/")
            if marker is None and not self._add_dir(".", here, buf, length, pbytes):
                return
            if marker is None or marker == ".":
                if not self._add_dir("..", parent, buf, length, pbytes):
                    return
                marker = None
            elif marker == "..":
                marker = None
        for name, attrs, _ in entries:
            if marker is not None and name <= marker:
                continue
            if not self._add_dir(name, attrs, buf, length, pbytes):
                return
        self._dll.FspFileSystemAddDirInfo(None, buf, length, pbytes)

    def _get_stream_info(self, fsp, cid, buf, length, pbytes):
        ctx = self._ctx(cid)
        items = []
        if not ctx.is_dir:
            items.append(("", self._attrs(ctx.path)["st_size"]))
        with self.lock:
            items += [(n, len(d)) for n, d in self.streams.get(ctx.path, {}).items()]
        for name, size in items:
            encoded = name.encode("utf-16-le")
            raw = (C.c_ubyte * (C.sizeof(STREAM_INFO) + len(encoded)))()
            si = STREAM_INFO.from_buffer(raw)
            si.Size = C.sizeof(raw)
            si.StreamSize = size
            si.StreamAllocationSize = (size + 4095) // 4096 * 4096
            C.memmove(C.addressof(raw) + C.sizeof(STREAM_INFO), encoded, len(encoded))
            if not self._dll.FspFileSystemAddStreamInfo(C.addressof(raw), buf, length, pbytes):
                return
        self._dll.FspFileSystemAddStreamInfo(None, buf, length, pbytes)

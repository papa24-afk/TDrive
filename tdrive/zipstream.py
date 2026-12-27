"""Builds a .zip of TDrive files while it is being sent, so a shared-folder download starts at once.

Files are stored uncompressed and every size is known in advance, so the archive's exact length is known before
the first byte goes out. That lets browsers show how much is left to download.
"""
import struct
import time
import zlib
from typing import AsyncIterator, Iterator

_MAX32 = 0xFFFFFFFF
_FLAGS = 0x08 | 0x800


def _dos_time(ts: float) -> tuple[int, int]:
    t = time.localtime(ts or time.time())
    if t.tm_year < 1980:
        return 0, (1 << 5) | 1
    return ((t.tm_hour << 11) | (t.tm_min << 5) | (t.tm_sec // 2),
            ((t.tm_year - 1980) << 9) | (t.tm_mon << 5) | t.tm_mday)


def _local_header(name: bytes, size: int, mtime: float) -> bytes:
    big = size >= _MAX32
    dtime, ddate = _dos_time(mtime)
    extra = struct.pack("<HHQQ", 1, 16, 0, 0) if big else b""
    return struct.pack("<IHHHHHIIIHH", 0x04034B50, 45 if big else 20, _FLAGS, 0, dtime, ddate, 0,
                       _MAX32 if big else 0, _MAX32 if big else 0, len(name), len(extra)) + name + extra


def _descriptor(crc: int, size: int) -> bytes:
    if size >= _MAX32:
        return struct.pack("<IIQQ", 0x08074B50, crc, size, size)
    return struct.pack("<IIII", 0x08074B50, crc, size, size)


def _central(name: bytes, size: int, mtime: float, crc: int, offset: int) -> bytes:
    big_size, big_off = size >= _MAX32, offset >= _MAX32
    fields = ([size, size] if big_size else []) + ([offset] if big_off else [])
    extra = struct.pack("<HH", 1, 8 * len(fields)) + struct.pack(f"<{len(fields)}Q", *fields) if fields else b""
    need = 45 if fields else 20
    dtime, ddate = _dos_time(mtime)
    return struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, need, need, _FLAGS, 0, dtime, ddate, crc,
                       _MAX32 if big_size else size, _MAX32 if big_size else size, len(name), len(extra), 0, 0, 0,
                       0, _MAX32 if big_off else offset) + name + extra


def _end(count: int, cd_start: int, cd_size: int) -> bytes:
    out = b""
    if count >= 0xFFFF or cd_start >= _MAX32 or cd_size >= _MAX32:
        z64_at = cd_start + cd_size
        out += struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, count, count, cd_size, cd_start)
        out += struct.pack("<IIQI", 0x07064B50, 0, z64_at, 1)
    return out + struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, min(count, 0xFFFF), min(count, 0xFFFF),
                             min(cd_size, _MAX32), min(cd_start, _MAX32), 0)


def _names(entries: list) -> Iterator[tuple[bytes, object]]:
    for arcname, rec in entries:
        yield arcname.replace("\\", "/").encode("utf-8"), rec


def zip_size(entries: list) -> int:
    """The exact length of the archive zip_pieces produces for entries."""
    offset = 0
    central = 0
    for name, rec in _names(entries):
        mtime = getattr(rec, "modified_at", 0) or 0
        central += len(_central(name, rec.size, mtime, 0, offset))
        offset += len(_local_header(name, rec.size, mtime)) + rec.size + len(_descriptor(0, rec.size))
    return offset + central + len(_end(len(entries), offset, central))


async def zip_pieces(engine, entries: list) -> AsyncIterator[bytes]:
    """Yields a stored (uncompressed) zip of entries, a list of (path in zip, FileRecord), as it is read."""
    offset = 0
    records = []
    for name, rec in _names(entries):
        mtime = getattr(rec, "modified_at", 0) or 0
        header = _local_header(name, rec.size, mtime)
        yield header
        crc = 0
        sent = 0
        if rec.size > 0:
            async for piece in engine.iter_range(rec, 0, rec.size - 1):
                crc = zlib.crc32(piece, crc)
                sent += len(piece)
                yield bytes(piece)
        if sent != rec.size:
            raise IOError(f"{rec.name}: read {sent} of {rec.size} bytes")
        yield _descriptor(crc, rec.size)
        records.append((name, rec.size, mtime, crc, offset))
        offset += len(header) + rec.size + len(_descriptor(crc, rec.size))
    central = b"".join(_central(*r) for r in records)
    yield central + _end(len(records), offset, len(central))

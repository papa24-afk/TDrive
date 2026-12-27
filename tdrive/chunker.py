import asyncio
from pathlib import Path
from typing import AsyncIterator, Iterator


def iter_file_chunks(path: Path, chunk_size: int) -> Iterator[bytes]:
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk_size)
            if not block:
                return
            yield block


async def aiter_file_chunks(path: Path, chunk_size: int) -> AsyncIterator[bytes]:
    f = await asyncio.to_thread(open, path, "rb")
    try:
        while True:
            block = await asyncio.to_thread(f.read, chunk_size)
            if not block:
                return
            yield block
            del block
    finally:
        f.close()


async def rechunk(stream: AsyncIterator[bytes], chunk_size: int) -> AsyncIterator[bytes]:
    buf = bytearray()
    async for piece in stream:
        if not piece:
            continue
        buf += piece
        while len(buf) >= chunk_size:
            block = bytes(buf[:chunk_size])
            del buf[:chunk_size]
            yield block
    if buf:
        yield bytes(buf)

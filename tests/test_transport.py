import asyncio
import os
from types import SimpleNamespace

import pytest

from tdrive.transport import _REQUEST, TelegramTransport


class FakeClient:
    """Mimics Telethon's iter_download: offset in bytes, limit in request-sized chunks, stops at end of file."""

    def __init__(self, data: bytes):
        self.data = data
        self.calls = []
        self.active = 0
        self.peak = 0

    async def download_media(self, msg, file=bytes):
        return self.data

    async def iter_download(self, media, offset=0, limit=None, request_size=_REQUEST, file_size=None):
        self.calls.append((offset, limit))
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            pos = offset
            sent = 0
            while pos < len(self.data) and (limit is None or sent < limit):
                await asyncio.sleep(0.001)
                yield self.data[pos:pos + request_size]
                pos += request_size
                sent += 1
        finally:
            self.active -= 1


@pytest.mark.parametrize("size", [100, _REQUEST, _REQUEST + 1, 3 * _REQUEST + 7, 40 * _REQUEST - 3,
                                  20 * 1024 * 1024 + 16])
def test_parallel_fetch_reassembles_exactly(size):
    data = os.urandom(size)
    client = FakeClient(data)
    transport = TelegramTransport(None, 1, "x", None, [])
    msg = SimpleNamespace(file=SimpleNamespace(size=size), media=object())
    result = asyncio.run(transport._fetch_parallel(client, msg))
    assert result == data
    if size > _REQUEST:
        assert all(offset % _REQUEST == 0 for offset, _ in client.calls)
        assert client.peak > 1

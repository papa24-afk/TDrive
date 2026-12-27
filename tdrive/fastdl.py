"""Downloads one Telegram file over several connections at once.

A single Telegram connection tops out around 1 MB/s no matter how many requests are queued on it, so this keeps a
small pool of extra connections per data center and spreads 512 KB requests across them.
"""
import asyncio
import copy
import logging
from typing import Optional

log = logging.getLogger("tdrive.fastdl")

REQUEST = 512 * 1024
CONNECTIONS = 6
IN_FLIGHT = 2


class SenderPool:
    def __init__(self, client, connections: int = CONNECTIONS):
        self.client = client
        self.connections = connections
        self._senders: dict[int, list] = {}
        self._auth_keys: dict[int, object] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    async def _create(self, dc_id: int):
        from telethon.network import MTProtoSender
        from telethon.tl import functions
        from telethon.tl.alltlobjects import LAYER

        client = self.client
        dc = await client._get_dc(dc_id)
        home = dc_id == client.session.dc_id
        auth_key = client.session.auth_key if home else self._auth_keys.get(dc_id)
        sender = MTProtoSender(auth_key, loggers=client._log)
        await sender.connect(client._connection(dc.ip_address, dc.port, dc.id, loggers=client._log,
                                                proxy=client._proxy, local_addr=client._local_addr))
        init = copy.copy(client._init_request)
        if auth_key is None:
            auth = await client(functions.auth.ExportAuthorizationRequest(dc_id))
            init.query = functions.auth.ImportAuthorizationRequest(id=auth.id, bytes=auth.bytes)
        else:
            init.query = functions.help.GetConfigRequest()
        await sender.send(functions.InvokeWithLayerRequest(LAYER, init))
        if not home and dc_id not in self._auth_keys:
            self._auth_keys[dc_id] = sender.auth_key
        return sender

    async def get(self, dc_id: int) -> list:
        lock = self._locks.setdefault(dc_id, asyncio.Lock())
        async with lock:
            senders = self._senders.get(dc_id)
            if not senders:
                first = await self._create(dc_id)
                rest = await asyncio.gather(*(self._create(dc_id) for _ in range(self.connections - 1)),
                                            return_exceptions=True)
                senders = [first] + [s for s in rest if not isinstance(s, BaseException)]
                self._senders[dc_id] = senders
                log.info("Opened %d download connections to DC %d", len(senders), dc_id)
            return senders

    async def drop(self, dc_id: Optional[int] = None) -> None:
        ids = [dc_id] if dc_id is not None else list(self._senders)
        for i in ids:
            for sender in self._senders.pop(i, []):
                try:
                    await sender.disconnect()
                except Exception:
                    pass

    async def fetch(self, media, size: int) -> bytes:
        """Downloads the whole file behind a message's media. Raises on any problem so the caller can fall back."""
        return await self.fetch_range(media, 0, size, size)

    async def fetch_range(self, media, offset: int, length: int, size: int) -> bytes:
        """Downloads bytes [offset, offset + length) of the file behind a message's media."""
        from telethon import utils
        from telethon.tl.functions.upload import GetFileRequest
        from telethon.tl.types.upload import File

        dc_id, location = utils.get_input_location(media)
        if dc_id is None:
            dc_id = self.client.session.dc_id
        senders = await self.get(dc_id)
        end = min(size, offset + length)
        first, last = offset // REQUEST, (end - 1) // REQUEST
        count = last - first + 1
        parts: list[Optional[bytes]] = [None] * count
        queue: asyncio.Queue = asyncio.Queue()
        for i in range(count):
            queue.put_nowait(i)

        async def worker(sender) -> None:
            while True:
                try:
                    i = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                result = await sender.send(GetFileRequest(location, offset=(first + i) * REQUEST, limit=REQUEST))
                if not isinstance(result, File):
                    raise ConnectionError("Telegram redirected the download")
                parts[i] = result.bytes

        workers = [asyncio.ensure_future(worker(s)) for s in senders for _ in range(IN_FLIGHT)]
        try:
            await asyncio.gather(*workers)
        except BaseException:
            for w in workers:
                w.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            raise
        skip = offset - first * REQUEST
        data = b"".join(p or b"" for p in parts)[skip:skip + end - offset]
        if len(data) != end - offset:
            raise ConnectionError(f"Incomplete download: {len(data)} of {end - offset} bytes")
        return data

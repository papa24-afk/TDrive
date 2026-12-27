import asyncio
import hashlib
import io
import itertools
import logging
import os
from collections import OrderedDict
from pathlib import Path
from typing import Awaitable, Callable, Optional

from .config import SAVED_MESSAGES, Target

log = logging.getLogger("tdrive.transport")

_REQUEST = 512 * 1024
_STREAMS = 4

ProgressFn = Callable[[int, int], None]
WaitFn = Callable[[int], None]


class ChunkMissing(Exception):
    pass


class NoTargets(Exception):
    pass


class Transport:
    """Stores opaque encrypted blobs as messages and returns their message ids."""

    def __init__(self, targets: list[Target]):
        self.targets = list(targets)
        self._rr = itertools.count()

    def upload_targets(self) -> list[Target]:
        return [t for t in self.targets if t.upload_enabled]

    def next_target(self) -> int:
        enabled = self.upload_targets()
        if not enabled:
            raise NoTargets("No storage channel is enabled for uploads")
        return enabled[next(self._rr) % len(enabled)].channel_id

    async def start(self) -> list[str]:
        return []

    async def stop(self) -> None:
        pass

    async def set_targets(self, targets: list[Target]) -> list[str]:
        self.targets = list(targets)
        return []

    async def upload(self, channel_id: int, data: bytes, name: str,
                     progress: Optional[ProgressFn] = None, on_wait: Optional[WaitFn] = None,
                     caption: str = "") -> int:
        raise NotImplementedError

    async def existing(self, channel_id: int, message_ids: list[int]) -> set[int]:
        raise NotImplementedError

    async def download(self, channel_id: int, message_id: int, on_wait: Optional[WaitFn] = None) -> bytes:
        raise NotImplementedError

    async def download_range(self, channel_id: int, message_id: int, offset: int, length: int) -> bytes:
        """Bytes [offset, offset + length) of a stored message's file."""
        data = await self.download(channel_id, message_id)
        return data[offset:offset + length]

    async def delete(self, channel_id: int, message_ids: list[int]) -> None:
        raise NotImplementedError

    async def send_backup(self, data: bytes, caption: str) -> None:
        raise NotImplementedError

    async def fetch_latest_backup(self, tag: str, known: Optional[str] = None) -> Optional[tuple[bytes, str]]:
        raise NotImplementedError

    async def backup_captions(self, tag: str, limit: int = 20) -> list[tuple[int, str]]:
        raise NotImplementedError

    async def fetch_backup(self, ref: int) -> bytes:
        raise NotImplementedError

    async def send_journal(self, data: bytes, caption: str) -> None:
        raise NotImplementedError

    async def fetch_journal(self, tag: str, after_id: int) -> list[tuple[int, bytes, str]]:
        raise NotImplementedError


def backup_stamp(caption: str) -> Optional[str]:
    import re

    m = re.search(r"time=(\d+)", caption or "")
    return m.group(1) if m else None


class LocalTransport(Transport):
    """Offline transport that keeps blobs in a folder. Used for demo mode and tests."""

    def __init__(self, targets: list[Target], root: Path, latency: float = 0.0):
        super().__init__(targets)
        self.root = root
        self.latency = latency
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, channel_id: int) -> Path:
        d = self.root / str(channel_id)
        d.mkdir(exist_ok=True)
        return d

    def _next_id(self, channel_id: int) -> int:
        counter = self._dir(channel_id) / "_counter"
        value = int(counter.read_text()) + 1 if counter.exists() else 1
        counter.write_text(str(value))
        return value

    async def upload(self, channel_id, data, name, progress=None, on_wait=None, caption="") -> int:
        msg_id = self._next_id(channel_id)
        step = max(1, len(data) // 8)
        for sent in range(0, len(data), step):
            if self.latency:
                await asyncio.sleep(self.latency / 8)
            if progress:
                progress(min(sent + step, len(data)), len(data))
        await asyncio.to_thread((self._dir(channel_id) / f"{msg_id}.bin").write_bytes, data)
        return msg_id

    async def existing(self, channel_id, message_ids) -> set[int]:
        d = self._dir(channel_id)
        return {m for m in message_ids if (d / f"{m}.bin").exists()}

    async def download(self, channel_id, message_id, on_wait=None) -> bytes:
        if self.latency:
            await asyncio.sleep(self.latency)
        path = self._dir(channel_id) / f"{message_id}.bin"
        if not path.exists():
            raise ChunkMissing(f"message {message_id} not found in {channel_id}")
        return await asyncio.to_thread(path.read_bytes)

    async def download_range(self, channel_id, message_id, offset, length) -> bytes:
        if self.latency:
            await asyncio.sleep(self.latency / 4)
        path = self._dir(channel_id) / f"{message_id}.bin"
        if not path.exists():
            raise ChunkMissing(f"message {message_id} not found in {channel_id}")

        def read() -> bytes:
            with open(path, "rb") as f:
                f.seek(offset)
                return f.read(length)
        return await asyncio.to_thread(read)

    async def delete(self, channel_id, message_ids) -> None:
        for mid in message_ids:
            try:
                os.remove(self._dir(channel_id) / f"{mid}.bin")
            except FileNotFoundError:
                pass

    async def send_backup(self, data, caption) -> None:
        d = self._dir(-1)
        n = self._next_id(-3)
        (d / f"old-{n}.bin").write_bytes(data)
        (d / f"old-{n}.txt").write_text(caption)
        (d / "backup.bin").write_bytes(data)
        (d / "backup.txt").write_text(caption)

    async def backup_captions(self, tag, limit=20):
        d = self._dir(-1)
        found = sorted(d.glob("old-*.txt"), key=lambda p: -int(p.stem[4:]))[:limit]
        return [(int(p.stem[4:]), p.read_text()) for p in found]

    async def fetch_backup(self, ref):
        return (self._dir(-1) / f"old-{ref}.bin").read_bytes()

    async def fetch_latest_backup(self, tag, known=None):
        d = self._dir(-1)
        if not (d / "backup.bin").exists():
            return None
        caption = (d / "backup.txt").read_text()
        if known and backup_stamp(caption) == known:
            return b"", caption
        return (d / "backup.bin").read_bytes(), caption

    async def send_journal(self, data, caption) -> None:
        d = self._dir(-2)
        n = self._next_id(-2)
        (d / f"{n}.bin").write_bytes(data)
        (d / f"{n}.txt").write_text(caption)

    async def fetch_journal(self, tag, after_id):
        d = self._dir(-2)
        out = []
        for p in sorted(d.glob("*.bin"), key=lambda x: int(x.stem)):
            n = int(p.stem)
            if n > after_id:
                out.append((n, p.read_bytes(), (d / f"{n}.txt").read_text()))
        return out


async def with_retry(factory: Callable[[], Awaitable], on_wait: Optional[WaitFn] = None,
                     attempts: int = 6, max_flood_waits: int = 20):
    from telethon import errors

    failures = 0
    floods = 0
    while True:
        try:
            return await factory()
        except errors.RPCError as e:
            seconds = getattr(e, "seconds", None)
            if seconds is None or floods >= max_flood_waits:
                raise
            floods += 1
            log.warning("Telegram rate limit, waiting %ss", seconds)
            if on_wait:
                on_wait(int(seconds) + 1)
            await asyncio.sleep(int(seconds) + 1)
            if on_wait:
                on_wait(0)
        except (ConnectionError, OSError, asyncio.TimeoutError) as e:
            failures += 1
            if failures >= attempts:
                raise
            delay = min(30, 2 ** failures)
            log.warning("Network error %r, retrying in %ss", e, delay)
            await asyncio.sleep(delay)


async def _ensure_connected(client) -> None:
    if hasattr(client, "is_connected") and not client.is_connected():
        await client.connect()


class TelegramTransport(Transport):
    """Round-robins chunks across channels. Each channel may be written by a dedicated bot or by the user account."""

    def __init__(self, user_client, api_id: int, api_hash: str, session_dir: Path, targets: list[Target]):
        super().__init__(targets)
        self.user = user_client
        self.api_id = api_id
        self.api_hash = api_hash
        self.session_dir = session_dir
        self._bots: dict[str, object] = {}
        self._peers: dict[tuple[int, int], object] = {}
        self._dialogs_loaded = False
        self._fast = None
        self._fast_off_until = 0.0
        self._media_cache: OrderedDict = OrderedDict()

    async def start(self) -> list[str]:
        return await self._prepare()

    async def set_targets(self, targets: list[Target]) -> list[str]:
        self.targets = list(targets)
        return await self._prepare()

    async def _prepare(self) -> list[str]:
        problems = []
        for t in self.targets:
            try:
                client = await self._client_for(t)
                await self._peer(client, t.channel_id)
            except Exception as e:
                problems.append(f"{t.label}: {e}")
        return problems

    async def _bot(self, token: str):
        from telethon import TelegramClient

        client = self._bots.get(token)
        if client is None:
            name = "bot_" + hashlib.sha256(token.encode()).hexdigest()[:16]
            client = TelegramClient(str(self.session_dir / name), self.api_id, self.api_hash)
            await client.start(bot_token=token)
            self._bots[token] = client
        return client

    async def _client_for(self, target: Target):
        if target.bot_token and target.channel_id != SAVED_MESSAGES:
            client = await self._bot(target.bot_token)
        else:
            client = self.user
        await _ensure_connected(client)
        return client

    def _target(self, channel_id: int) -> Target:
        for t in self.targets:
            if t.channel_id == channel_id:
                return t
        return Target(channel_id, upload_enabled=False)

    async def _peer(self, client, channel_id: int):
        key = (id(client), channel_id)
        if key in self._peers:
            return self._peers[key]
        if channel_id == SAVED_MESSAGES:
            peer = await client.get_input_entity("me")
        else:
            try:
                peer = await client.get_input_entity(channel_id)
            except ValueError:
                if client is not self.user or self._dialogs_loaded:
                    raise
                await self.user.get_dialogs()
                self._dialogs_loaded = True
                peer = await client.get_input_entity(channel_id)
        self._peers[key] = peer
        return peer

    async def upload(self, channel_id, data, name, progress=None, on_wait=None, caption="") -> int:
        target = self._target(channel_id)

        async def send():
            client = await self._client_for(target)
            peer = await self._peer(client, channel_id)
            bio = io.BytesIO(data)
            bio.name = name
            return await client.send_file(peer, bio, force_document=True, progress_callback=progress, caption=caption,
                                          part_size_kb=512)

        msg = await with_retry(send, on_wait)
        return msg.id

    async def download(self, channel_id, message_id, on_wait=None) -> bytes:
        readers = []
        target = self._target(channel_id)
        if target.bot_token and channel_id != SAVED_MESSAGES:
            readers.append(await self._bot(target.bot_token))
        readers.append(self.user)
        last_error: Optional[Exception] = None
        for client in readers:
            try:
                async def get_msg():
                    await _ensure_connected(client)
                    peer = await self._peer(client, channel_id)
                    return await client.get_messages(peer, ids=message_id)

                msg = await with_retry(get_msg, on_wait)
                if msg is None or msg.media is None:
                    raise ChunkMissing(f"message {message_id} missing in {target.label}")
                return await self._fetch_parallel(client, msg, on_wait)
            except ChunkMissing:
                raise
            except Exception as e:
                last_error = e
        raise last_error or ChunkMissing(str(message_id))

    async def _media(self, channel_id: int, message_id: int, fresh: bool = False):
        key = (channel_id, message_id)
        if not fresh and key in self._media_cache:
            self._media_cache.move_to_end(key)
            return self._media_cache[key]
        client = self.user

        async def get_msg():
            await _ensure_connected(client)
            peer = await self._peer(client, channel_id)
            return await client.get_messages(peer, ids=message_id)

        msg = await with_retry(get_msg)
        if msg is None or msg.media is None:
            raise ChunkMissing(f"message {message_id} missing")
        entry = (msg.media, msg.file.size if msg.file and msg.file.size else 0)
        self._media_cache[key] = entry
        while len(self._media_cache) > 256:
            self._media_cache.popitem(last=False)
        return entry

    async def download_range(self, channel_id, message_id, offset, length) -> bytes:
        import time

        from .fastdl import REQUEST, SenderPool

        for attempt in range(2):
            media, size = await self._media(channel_id, message_id, fresh=attempt > 0)
            if time.monotonic() >= self._fast_off_until:
                if self._fast is None:
                    self._fast = SenderPool(self.user)
                try:
                    return await self._fast.fetch_range(media, offset, length, size)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    if "FILE_REFERENCE" in str(e) and attempt == 0:
                        continue
                    log.warning("Fast range download unavailable (%r)", e)
                    self._fast_off_until = time.monotonic() + 300
                    await self._fast.drop()
            first = offset // REQUEST
            end = min(size, offset + length)
            blocks = (end - 1) // REQUEST - first + 1

            async def fetch() -> bytes:
                await _ensure_connected(self.user)
                buf = bytearray()
                async for part in self.user.iter_download(media, offset=first * REQUEST, limit=blocks,
                                                          request_size=REQUEST, file_size=size):
                    buf += part
                return bytes(buf)

            try:
                data = await with_retry(fetch)
            except Exception as e:
                if "FILE_REFERENCE" in str(e) and attempt == 0:
                    continue
                raise
            skip = offset - first * REQUEST
            return data[skip:skip + end - offset]
        raise ConnectionError("Could not read the stored piece")

    async def _fetch_fast(self, client, msg, size: int) -> Optional[bytes]:
        """Several connections at once; None when that is unavailable so the single-connection path is used."""
        import time

        from .fastdl import SenderPool

        if client is not self.user or time.monotonic() < self._fast_off_until:
            return None
        if self._fast is None:
            self._fast = SenderPool(client)
        try:
            return await self._fast.fetch(msg.media, size)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("Fast download unavailable (%r); using one connection for a while", e)
            self._fast_off_until = time.monotonic() + 300
            await self._fast.drop()
            return None

    async def _fetch_parallel(self, client, msg, on_wait=None) -> bytes:
        """Downloads one stored piece as several concurrent ranges of 512 KB requests instead of one slow stream."""
        size = msg.file.size if msg.file and msg.file.size else 0
        if size > _REQUEST:
            data = await self._fetch_fast(client, msg, size)
            if data is not None:
                return data
        if size <= _REQUEST:
            async def small():
                await _ensure_connected(client)
                return await client.download_media(msg, file=bytes)
            return await with_retry(small, on_wait)
        requests = -(-size // _REQUEST)
        streams = min(_STREAMS, requests)
        per_stream = -(-requests // streams)

        async def segment(first: int, count: int) -> bytes:
            async def fetch() -> bytes:
                await _ensure_connected(client)
                buf = bytearray()
                async for part in client.iter_download(msg.media, offset=first * _REQUEST, limit=count,
                                                       request_size=_REQUEST, file_size=size):
                    buf += part
                return bytes(buf)
            return await with_retry(fetch, on_wait)

        ranges = [(i * per_stream, min(per_stream, requests - i * per_stream)) for i in range(streams)]
        parts = await asyncio.gather(*(segment(first, count) for first, count in ranges if count > 0))
        data = b"".join(parts)[:size]
        if len(data) != size:
            raise ConnectionError(f"Incomplete download: {len(data)} of {size} bytes")
        return data

    async def existing(self, channel_id, message_ids) -> set[int]:
        client = await self._client_for(self._target(channel_id))
        peer = await self._peer(client, channel_id)
        msgs = await with_retry(lambda: client.get_messages(peer, ids=list(message_ids)))
        return {m.id for m in msgs if m is not None and getattr(m, "media", None) is not None}

    async def delete(self, channel_id, message_ids) -> None:
        client = await self._client_for(self._target(channel_id))
        peer = await self._peer(client, channel_id)
        for i in range(0, len(message_ids), 100):
            batch = message_ids[i:i + 100]
            await with_retry(lambda: client.delete_messages(peer, batch))

    async def send_backup(self, data, caption) -> None:
        async def send():
            if not self.user.is_connected():
                await self.user.connect()
            bio = io.BytesIO(data)
            bio.name = "tdrive-index.bin"
            return await self.user.send_file("me", bio, caption=caption, force_document=True)
        await with_retry(send)

    async def fetch_latest_backup(self, tag, known=None):
        async for msg in self.user.iter_messages("me", search=tag, limit=20):
            if msg.media and msg.message and msg.message.startswith(tag):
                if known and backup_stamp(msg.message) == known:
                    return b"", msg.message
                data = await with_retry(lambda: self.user.download_media(msg, file=bytes))
                return data, msg.message
        return None

    async def backup_captions(self, tag, limit=20):
        out = []
        async for msg in self.user.iter_messages("me", search=tag, limit=limit):
            if msg.media and msg.message and msg.message.startswith(tag):
                out.append((msg.id, msg.message))
        return out

    async def fetch_backup(self, ref):
        msg = await self.user.get_messages("me", ids=ref)
        if msg is None or not msg.media:
            raise FileNotFoundError("The index backup message is gone")
        return await with_retry(lambda: self.user.download_media(msg, file=bytes))

    async def send_journal(self, data, caption) -> None:
        async def send():
            bio = io.BytesIO(data)
            bio.name = "tdrive-added.bin"
            return await self.user.send_file("me", bio, caption=caption, force_document=True)
        await with_retry(send)

    async def fetch_journal(self, tag, after_id):
        found = []
        async for msg in self.user.iter_messages("me", search=tag, min_id=after_id, limit=200, reverse=True):
            if msg.media and msg.message and msg.message.startswith(tag):
                found.append(msg)
        out = []
        for msg in sorted(found, key=lambda m: m.id):
            data = await with_retry(lambda m=msg: self.user.download_media(m, file=bytes))
            out.append((msg.id, data, msg.message))
        return out

    async def stop(self) -> None:
        if self._fast is not None:
            await self._fast.drop()
            self._fast = None
        for client in self._bots.values():
            try:
                await client.disconnect()
            except Exception:
                pass
        self._bots.clear()

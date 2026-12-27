import asyncio
import concurrent.futures
import hashlib
import itertools
import json
import logging
import mimetypes
import os
import re
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path
from typing import AsyncIterator, Callable, Coroutine, Optional

from cryptography.exceptions import InvalidTag

from .chunker import aiter_file_chunks
from .config import CHUNK_SIZE, Settings, Target
from .credentials import builtin as builtin_credentials
from .crypto import NONCE_SIZE, ChunkCipher, Vault, WrongPassword, chunk_aad, derive_key
from .db import ROOT_ID, ChunkRecord, Database, FileRecord
from .transport import ChunkMissing, LocalTransport, TelegramTransport, Transport

log = logging.getLogger("tdrive.engine")

BACKUP_TAG = "#tdrive-index-backup"
CHUNK_CAPTION = ("TDrive data. Do not delete: this is an encrypted piece of a file in your TDrive, and "
                 "deleting it permanently breaks that file.")
_INDEX_AAD = b"tdrive-index"
JOURNAL_TAG = "#tdrive-added"
JOURNAL_PAGE = 200
_JOURNAL_AAD = b"tdrive-journal"


class JobCancelled(Exception):
    pass


class IntegrityError(Exception):
    pass


class Locked(Exception):
    pass


class Job:
    def __init__(self, job_id: int, kind: str, name: str, total: int, source: str = "app"):
        self.id = job_id
        self.kind = kind
        self.name = name
        self.total = total
        self.source = source
        self.state = "queued"
        self.error = ""
        self.done = 0
        self.speed = 0.0
        self.paused = False
        self.cancelled = False
        self.wait_seconds = 0
        self.retry: Optional[Callable[[], "Job"]] = None
        self.result_path: Optional[str] = None
        self.file_id: Optional[int] = None
        self.pending_file_id: Optional[int] = None
        self.resumed = False
        self.dest = ""
        self.quiet = False
        self._base = 0
        self._chunks: dict[int, int] = {}
        self._last_emit = 0.0
        self._last_done = 0
        self._last_time = time.monotonic()

    def chunk_progress(self, index: int, value: int) -> None:
        self._chunks[index] = value
        self.done = self._base + sum(self._chunks.values())

    def chunk_done(self, index: int, size: int) -> None:
        self._chunks.pop(index, None)
        self._base += size
        self.done = self._base + sum(self._chunks.values())

    def add(self, n: int) -> None:
        self._base += n
        self.done = self._base + sum(self._chunks.values())

    async def checkpoint(self) -> None:
        while self.paused and not self.cancelled:
            await asyncio.sleep(0.2)
        if self.cancelled:
            raise JobCancelled()

    @property
    def finished(self) -> bool:
        return self.state in ("done", "failed", "cancelled")

    def snapshot(self) -> dict:
        state = "paused" if self.paused and not self.finished else self.state
        if self.wait_seconds and not self.finished:
            state = "waiting"
        return {"id": self.id, "kind": self.kind, "name": self.name, "total": self.total, "done": self.done,
                "speed": self.speed, "state": state, "error": self.error, "wait": self.wait_seconds,
                "source": self.source, "can_retry": self.retry is not None, "path": self.result_path,
                "file_id": self.file_id, "dest": self.dest, "resumed": self.resumed}


class Engine:
    def __init__(self, base: Path, settings: Settings, demo: bool = False, chunk_size: int = CHUNK_SIZE,
                 read_only: bool = False):
        self.read_only = read_only
        self.base = base
        self.settings = settings
        self.demo = demo
        self.chunk_size = chunk_size
        self.vault = Vault(base / "vault.json")
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="tdrive-engine", daemon=True)
        self.client = None
        self.transport: Optional[Transport] = None
        self.db: Optional[Database] = None
        self.cipher: Optional[ChunkCipher] = None
        self.on_job: Optional[Callable[[dict], None]] = None
        self.on_notice: Optional[Callable[[str], None]] = None
        self.thumbnailer: Optional[Callable[[str], Optional[bytes]]] = None
        self.import_listeners: list[Callable[[list[str]], None]] = []
        self.journal_skipped = 0
        self.jobs: dict[int, Job] = {}
        self._job_ids = itertools.count(1)
        self._jobs_lock = threading.Lock()
        self._cache: OrderedDict = OrderedDict()
        self._inflight: dict = {}
        self._file_slots: Optional[asyncio.Semaphore] = None
        self._kick: Optional[asyncio.Event] = None
        self._tasks: list[asyncio.Task] = []
        self._dirty = False
        self._phone = ""
        self._code_hash = ""

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coro: Coroutine) -> concurrent.futures.Future:
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def run_sync(self, coro: Coroutine, timeout: Optional[float] = None):
        return self.submit(coro).result(timeout)

    async def call(self, coro: Coroutine):
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            return await coro
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, self.loop))

    def shutdown(self) -> None:
        async def _stop():
            current = asyncio.current_task()
            pending = [t for t in asyncio.all_tasks() if t is not current]
            for t in pending:
                t.cancel()
            if pending:
                await asyncio.wait(pending, timeout=5)
            if self.transport:
                await self.transport.stop()
            if self.client:
                await self.client.disconnect()
        try:
            self.run_sync(_stop(), timeout=10)
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=5)

    def notice(self, text: str) -> None:
        log.info(text)
        if self.on_notice:
            self.on_notice(text)

    def api_credentials(self) -> Optional[tuple[int, str]]:
        if self.settings.api_id and self.settings.api_hash:
            return int(self.settings.api_id), self.settings.api_hash
        return builtin_credentials()

    async def connect(self) -> bool:
        if self.demo:
            return True
        from telethon import TelegramClient

        creds = self.api_credentials()
        if creds is None:
            raise ValueError("API ID and API hash are required")
        if self.client is None:
            self.client = TelegramClient(str(self.base / "tdrive"), creds[0], creds[1])
        if not self.client.is_connected():
            await self.client.connect()
        return await self.client.is_user_authorized()

    async def send_code(self, phone: str) -> None:
        result = await self.client.send_code_request(phone)
        self._phone = phone
        self._code_hash = result.phone_code_hash

    async def sign_in_code(self, code: str) -> bool:
        from telethon.errors import SessionPasswordNeededError

        try:
            await self.client.sign_in(phone=self._phone, code=code, phone_code_hash=self._code_hash)
            return True
        except SessionPasswordNeededError:
            return False

    async def sign_in_password(self, password: str) -> None:
        await self.client.sign_in(password=password)

    async def account_name(self) -> str:
        if self.demo:
            return "Demo mode (local storage)"
        me = await self.client.get_me()
        name = " ".join(p for p in (me.first_name, me.last_name) if p)
        return f"{name} (+{me.phone})" if me.phone else name

    async def account_profile(self) -> dict:
        if self.demo:
            return {"name": "Demo User", "phone": "", "username": "local storage", "photo": None}
        me = await self.client.get_me()
        name = " ".join(p for p in (me.first_name, me.last_name) if p) or (me.username or "Telegram user")
        try:
            photo = await self.client.download_profile_photo(me, file=bytes, download_big=False)
        except Exception:
            photo = None
        return {"name": name, "phone": f"+{me.phone}" if me.phone else "",
                "username": f"@{me.username}" if me.username else "", "photo": photo}

    async def log_out(self) -> None:
        if self.client:
            await self.client.log_out()

    async def unlock(self, password: str) -> None:
        vault_restored = self.base / "vault.json.restored"
        if vault_restored.exists() and (self.base / "index.db.restored").exists():
            os.replace(vault_restored, self.vault.path)
        key = await asyncio.to_thread(self.vault.unlock, password)
        self.cipher = ChunkCipher(key)

    async def create_vault(self, password: str) -> None:
        key = await asyncio.to_thread(self.vault.create, password)
        self.cipher = ChunkCipher(key)

    def _bare_transport(self) -> Transport:
        if self.demo:
            return LocalTransport([], self.base / "blobs")
        return TelegramTransport(self.client, *self.api_credentials(), self.base, [])

    def _swap_restored_index(self) -> None:
        restored = self.base / "index.db.restored"
        if not restored.exists():
            return
        for suffix in ("", "-wal", "-shm"):
            p = self.base / f"index.db{suffix}"
            if p.exists():
                os.remove(p)
        os.replace(restored, self.base / "index.db")
        vault_restored = self.base / "vault.json.restored"
        if vault_restored.exists():
            os.replace(vault_restored, self.vault.path)

    async def open_storage(self) -> list[str]:
        if self.cipher is None:
            raise Locked("Vault is locked")
        self._swap_restored_index()
        current = self.base / "index.current"
        name = "index.db"
        if self.read_only and current.exists() and not (self.base / "index.db.restored").exists():
            candidate = current.read_text().strip()
            if (self.base / candidate).exists():
                name = candidate
        self.db = Database(self.base / name)
        removed = 0 if self.read_only else self.db.cleanup_incomplete()
        if removed:
            log.info("Removed %d incomplete uploads from a previous session", removed)
        targets = self.db.targets()
        if self.demo:
            self.transport = LocalTransport(targets, self.base / "blobs", latency=0.15)
        else:
            self.transport = TelegramTransport(self.client, *self.api_credentials(),
                                               self.base, targets)
        problems = await self.transport.start()
        self._file_slots = asyncio.Semaphore(max(1, self.settings.parallel_files))
        self._kick = asyncio.Event()
        self.db.add_listener(self._mark_dirty)
        if not self.read_only:
            self._tasks.append(asyncio.ensure_future(self._maintenance()))
        return problems

    def _mark_dirty(self) -> None:
        self._dirty = True

    def kick(self) -> None:
        if self._kick is not None:
            self.loop.call_soon_threadsafe(self._kick.set)

    async def _maintenance(self) -> None:
        last_trash_sweep = 0.0
        last_journal = 0.0
        while True:
            try:
                await asyncio.wait_for(self._kick.wait(), timeout=20)
            except asyncio.TimeoutError:
                pass
            self._kick.clear()
            try:
                await self.process_deletes()
                now = time.time()
                if now - last_journal > 60:
                    last_journal = now
                    try:
                        if await self.import_journal():
                            self.notice("New files from your phone were added")
                    except Exception as e:
                        log.warning("Could not check for files from other devices: %s", e)
                try:
                    await self.announce_new()
                except Exception as e:
                    log.warning("Could not tell other devices about new files yet: %s", e)
                if now - last_trash_sweep > 3600:
                    last_trash_sweep = now
                    cutoff = now - self.settings.trash_retention_days * 86400
                    if self.db.empty_trash(older_than=cutoff):
                        await self.process_deletes()
                last_backup = float(self.db.meta("last_backup", "0") or 0)
                if self._dirty and now - last_backup > 600 and not self.demo:
                    await self.backup_index()
                last_check = float(self.db.meta("last_check", "0") or 0)
                if now - last_check > 7 * 86400 and not self.demo:
                    before = {r.id for r in self.db.broken_files()}
                    await self.check_files()
                    newly = [r.name for r in self.db.broken_files() if r.id not in before]
                    if newly:
                        self.notice(f"{len(newly)} file(s) are damaged because their data was deleted from Telegram: "
                                    + ", ".join(newly[:3]) + ("..." if len(newly) > 3 else ""))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Maintenance pass failed")

    async def process_deletes(self) -> int:
        items = self.db.pending_deletes()
        if not items:
            return 0
        by_channel: dict[int, list[int]] = {}
        for channel_id, message_id in items:
            by_channel.setdefault(channel_id, []).append(message_id)
        cleared = 0
        for channel_id, ids in by_channel.items():
            try:
                await self.transport.delete(channel_id, ids)
                self.db.clear_pending([(channel_id, m) for m in ids])
                cleared += len(ids)
            except Exception as e:
                log.warning("Could not delete %d messages in %s: %s", len(ids), channel_id, e)
        return cleared

    async def set_targets(self, targets: list[Target]) -> list[str]:
        self.db.set_targets(targets)
        self._mark_dirty()
        return await self.transport.set_targets(targets)

    async def validate_target(self, target: Target) -> None:
        if self.demo:
            return
        probe = TelegramTransport(self.client, *self.api_credentials(), self.base, [target])
        probe._bots = self.transport._bots if isinstance(self.transport, TelegramTransport) else {}
        problems = await probe.start()
        if problems:
            raise ValueError(problems[0])

    def new_job(self, kind: str, name: str, total: int, source: str = "app") -> Job:
        with self._jobs_lock:
            job = Job(next(self._job_ids), kind, name, total, source)
            self.jobs[job.id] = job
        self._emit(job, force=True)
        return job

    def _emit(self, job: Job, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - job._last_emit < 0.25:
            return
        dt = now - job._last_time
        if dt > 0.2:
            inst = max(0, job.done - job._last_done) / dt
            job.speed = inst if job.speed == 0 else job.speed * 0.6 + inst * 0.4
            job._last_done = job.done
            job._last_time = now
        job._last_emit = now
        if self.on_job and not job.quiet:
            try:
                self.on_job(job.snapshot())
            except Exception:
                pass

    def _finish(self, job: Job, state: str, error: str = "") -> None:
        job.state = state
        job.error = error
        job.speed = 0.0
        self._emit(job, force=True)

    def pause_job(self, job_id: int, paused: bool) -> None:
        job = self.jobs.get(job_id)
        if job and not job.finished:
            job.paused = paused
            self._emit(job, force=True)

    def cancel_job(self, job_id: int) -> None:
        job = self.jobs.get(job_id)
        if job and not job.finished:
            job.cancelled = True
            job.paused = False
            if job.state == "queued":
                self._finish(job, "cancelled")

    def retry_job(self, job_id: int) -> Optional[Job]:
        job = self.jobs.get(job_id)
        if job and job.finished and job.retry:
            with self._jobs_lock:
                self.jobs.pop(job_id, None)
            return job.retry()
        return None

    def clear_finished(self) -> list[int]:
        with self._jobs_lock:
            ids = [j.id for j in self.jobs.values() if j.finished]
            for i in ids:
                self.jobs.pop(i, None)
        return ids

    def _require(self) -> None:
        if self.cipher is None or self.db is None:
            raise Locked("Vault is locked")

    async def _upload_chunk(self, file_id: int, index: int, data: bytes, job: Job) -> None:
        await job.checkpoint()
        channel_id = self.transport.next_target()
        nonce, ct = await asyncio.to_thread(self.cipher.encrypt, data, chunk_aad(index))
        plain_len = len(data)
        del data

        def progress(sent: int, total: int) -> None:
            job.chunk_progress(index, int(plain_len * sent / max(1, total)))
            self._emit(job)

        def on_wait(seconds: int) -> None:
            job.wait_seconds = seconds
            self._emit(job, force=True)

        message_id = await self.transport.upload(channel_id, ct, f"TDrive-data-{uuid.uuid4().hex[:12]}.bin", progress,
                                                 on_wait, caption=CHUNK_CAPTION)
        try:
            self.db.add_chunk(file_id, index, message_id, nonce, channel_id, plain_len)
        except Exception:
            await self.transport.delete(channel_id, [message_id])
            raise
        job.chunk_done(index, plain_len)
        self._emit(job)

    async def upload_stream(self, file_id: int, chunks: AsyncIterator[bytes], job: Job,
                            done: Optional[dict[int, int]] = None) -> tuple[int, str]:
        """Uploads every block not already stored. Stored blocks are only hashed, which makes uploads resumable."""
        done = done or {}
        sha = hashlib.sha256()
        total = 0
        index = 0
        slots = asyncio.Semaphore(max(1, self.settings.upload_workers))
        tasks: set[asyncio.Task] = set()

        async def run(i: int, block: bytes) -> None:
            try:
                await self.call(self._upload_chunk(file_id, i, block, job))
            finally:
                slots.release()

        it = chunks.__aiter__()
        try:
            while True:
                await slots.acquire()
                for t in [t for t in tasks if t.done()]:
                    tasks.discard(t)
                    t.result()
                await job.checkpoint()
                try:
                    block = await it.__anext__()
                except StopAsyncIteration:
                    slots.release()
                    break
                sha.update(block)
                total += len(block)
                if total > job.total:
                    job.total = total
                if done.get(index) == len(block):
                    job.add(len(block))
                    self._emit(job)
                    slots.release()
                elif index in done:
                    self.db.drop_chunk(file_id, index)
                    tasks.add(asyncio.ensure_future(run(index, block)))
                else:
                    tasks.add(asyncio.ensure_future(run(index, block)))
                index += 1
                del block
            if tasks:
                await asyncio.gather(*tasks)
            for stale in [i for i in done if i >= index]:
                self.db.drop_chunk(file_id, stale)
        except BaseException:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        finally:
            aclose = getattr(it, "aclose", None)
            if aclose:
                try:
                    await aclose()
                except Exception:
                    pass
        return total, sha.hexdigest()

    async def store_stream(self, parent_id: int, name: str, chunks: AsyncIterator[bytes], job: Job,
                           replace: bool, mime: Optional[str] = None, file_id: Optional[int] = None,
                           resumable: bool = False) -> FileRecord:
        self._require()
        if file_id is None:
            mime = mime or mimetypes.guess_type(name)[0] or "application/octet-stream"
            file_id = self.db.create_pending_file(parent_id, name, mime, self.chunk_size)
        done = {c.chunk_index: c.size for c in self.db.chunks(file_id)} if resumable else {}
        job.resumed = bool(done)
        job.state = "running"
        self._emit(job, force=True)
        try:
            size, digest = await self.upload_stream(file_id, chunks, job, done)
            rec = self.db.finalize_file(file_id, size, digest, replace=replace)
            if resumable:
                self.db.clear_upload(file_id)
        except BaseException as e:
            keep = resumable and not isinstance(e, JobCancelled)
            if not keep:
                self.db.abort_file(file_id)
                self.kick()
            if isinstance(e, (JobCancelled, asyncio.CancelledError)):
                self._finish(job, "cancelled")
            else:
                note = " (finished pieces are kept; Retry continues from there)" if keep else ""
                self._finish(job, "failed", (str(e) or e.__class__.__name__) + note)
            raise
        job.total = size
        job.done = size
        job.file_id = rec.id
        folder = self.db.path_of(rec.parent_id) if rec.parent_id else "/"
        job.dest = "My Drive" + ("" if folder == "/" else folder.replace("/", " / "))
        self._finish(job, "done")
        self.kick()
        return rec

    async def store_file(self, parent_id: int, name: str, path: Path, job: Job, replace: bool, origin: str,
                         file_id: Optional[int] = None) -> FileRecord:
        """Resumable upload of a local file. Pass file_id to continue an earlier, unfinished upload."""
        self._require()
        if file_id is not None:
            pending = self.db.pending_upload(file_id)
            if pending is None or not pending.source_unchanged():
                self.db.abort_file(file_id)
                self.kick()
                file_id = None
        if file_id is None:
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
            file_id = self.db.create_pending_file(parent_id, name, mime, self.chunk_size)
            self.db.register_upload(file_id, str(path), origin)
        job.pending_file_id = file_id
        chunk_size = self.db.get(file_id).chunk_size
        return await self.store_stream(parent_id, name, aiter_file_chunks(path, chunk_size), job, replace,
                                       file_id=file_id, resumable=True)

    def enqueue_upload(self, path: str, parent_id: int, file_id: Optional[int] = None) -> Job:
        p = Path(path)
        name = p.name
        if file_id is not None:
            pending = self.db.pending_upload(file_id)
            if pending is not None:
                name = pending.name
        job = self.new_job("upload", name, p.stat().st_size if p.exists() else 0)
        job.pending_file_id = file_id
        job.retry = lambda: self.enqueue_upload(path, parent_id, job.pending_file_id)
        self.submit(self._upload_local(job, p, parent_id, file_id))
        return job

    def resume_uploads(self) -> int:
        """Re-queues app uploads that were interrupted, continuing from their last stored piece."""
        count = 0
        for pending in self.db.pending_uploads("app"):
            if pending.source_unchanged():
                self.enqueue_upload(pending.source_path, pending.parent_id, pending.file_id)
                count += 1
        return count

    async def _upload_local(self, job: Job, path: Path, parent_id: int, file_id: Optional[int] = None) -> None:
        async with self._file_slots:
            if job.cancelled:
                self._finish(job, "cancelled")
                if file_id is not None:
                    self.db.abort_file(file_id)
                    self.kick()
                return
            try:
                rec = await self.store_file(parent_id, path.name, path, job, replace=False, origin="app",
                                            file_id=file_id)
            except BaseException as e:
                if not job.finished:
                    self._finish(job, "failed", str(e) or e.__class__.__name__)
                return
            if self.thumbnailer and (rec.mime or "").startswith("image/"):
                try:
                    thumb = await asyncio.to_thread(self.thumbnailer, str(path))
                    if thumb:
                        self.db.set_thumbnail(rec.id, thumb)
                except Exception:
                    log.exception("Thumbnail failed")

    def enqueue_upload_folder(self, path: str, parent_id: int) -> None:
        self.submit(self._upload_folder(Path(path), parent_id))

    async def _upload_folder(self, root: Path, parent_id: int) -> None:
        def walk():
            out = []
            for dirpath, dirnames, filenames in os.walk(root):
                rel = Path(dirpath).relative_to(root)
                out.append((rel, sorted(filenames)))
            return out
        try:
            folder_id = self.db.mkdir(parent_id, self.db.unique_name(parent_id, root.name))
            dirs = {Path("."): folder_id}
            for rel, files in await asyncio.to_thread(walk):
                if rel not in dirs:
                    dirs[rel] = self.db.mkdir(dirs[rel.parent], rel.name, exist_ok=True)
                for name in files:
                    self.enqueue_upload(str(root / rel / name), dirs[rel])
        except Exception as e:
            self.notice(f"Folder upload failed: {e}")

    async def get_chunk(self, row: ChunkRecord) -> bytes:
        key = (row.channel_id, row.message_id, row.chunk_index)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached
        fut = self._inflight.get(key)
        if fut is None:
            fut = asyncio.ensure_future(self._fetch_chunk(row))
            self._inflight[key] = fut

            def done(f, key=key):
                self._inflight.pop(key, None)
                if not f.cancelled():
                    f.exception()
            fut.add_done_callback(done)
        return await asyncio.shield(fut)

    async def check_files(self, progress: Optional[Callable[[int, int], None]] = None) -> dict:
        """Confirms every stored piece still exists in Telegram and flags files whose pieces were deleted."""
        self._require()
        refs = self.db.chunk_refs()
        by_channel: dict[int, list[int]] = {}
        for _, channel_id, message_id in refs:
            by_channel.setdefault(channel_id, []).append(message_id)
        total = sum(len(set(v)) for v in by_channel.values())
        done = 0
        missing: set[tuple[int, int]] = set()
        for channel_id, ids in by_channel.items():
            ids = sorted(set(ids))
            for i in range(0, len(ids), 100):
                batch = ids[i:i + 100]
                present = await self.transport.existing(channel_id, batch)
                missing.update((channel_id, m) for m in batch if m not in present)
                done += len(batch)
                if progress:
                    progress(done, total)
        broken = {fid for fid, ch, mid in refs if (ch, mid) in missing}
        self.db.set_check_results(broken)
        self.db.set_meta("last_check", str(time.time()))
        checked = len({fid for fid, _, _ in refs})
        return {"checked": checked, "pieces": total, "missing": len(missing),
                "broken": [r.name for r in self.db.broken_files()]}

    async def _fetch_chunk(self, row: ChunkRecord) -> bytes:
        try:
            blob = await self.transport.download(row.channel_id, row.message_id)
        except ChunkMissing:
            self.db.mark_broken_message(row.channel_id, row.message_id)
            raise
        try:
            plain = await asyncio.to_thread(self.cipher.decrypt, row.nonce, blob, chunk_aad(row.chunk_index))
        except InvalidTag:
            raise IntegrityError(f"Chunk {row.chunk_index} failed authentication") from None
        if len(plain) != row.size:
            raise IntegrityError(f"Chunk {row.chunk_index} has unexpected size")
        key = (row.channel_id, row.message_id, row.chunk_index)
        self._cache[key] = plain
        while len(self._cache) > max(1, self.settings.cache_chunks):
            self._cache.popitem(last=False)
        return plain

    async def iter_chunks(self, rec: FileRecord, first: int, last: int) -> AsyncIterator[bytes]:
        self._require()
        if last < first:
            return
        rows = {r.chunk_index: r for r in self.db.chunks(rec.id)}
        window = max(1, self.settings.download_workers)
        pending: deque = deque()
        nxt = first

        def schedule() -> None:
            nonlocal nxt
            row = rows.get(nxt)
            if row is None:
                raise ChunkMissing(f"Chunk {nxt} of {rec.name} is not in the index")
            pending.append(asyncio.ensure_future(self.call(self.get_chunk(row))))
            nxt += 1

        try:
            while nxt <= last and len(pending) < window:
                schedule()
            while pending:
                data = await pending.popleft()
                if nxt <= last:
                    schedule()
                yield data
        finally:
            for f in pending:
                f.cancel()

    async def iter_range(self, rec: FileRecord, start: int, end: int, piece: int = 1 << 20) -> AsyncIterator[bytes]:
        cs = rec.chunk_size
        first, last = start // cs, end // cs
        pos = first * cs
        async for data in self.iter_chunks(rec, first, last):
            lo = max(0, start - pos)
            hi = min(len(data), end - pos + 1)
            view = memoryview(data)[lo:hi]
            for i in range(0, len(view), piece):
                yield bytes(view[i:i + piece])
            pos += len(data)

    async def stream_range(self, rec: FileRecord, start: int, end: int, window: int = 1 << 20,
                           ahead: int = 3) -> AsyncIterator[bytes]:
        """Playback reads: fetches only the requested bytes in 1 MB steps, so media starts before whole pieces arrive.

        Pieces already in memory are served from there. Slices are decrypted without the piece's tag (see
        ChunkCipher.decrypt_slice); downloads, the T: drive and share-link downloads still verify whole pieces.
        """
        self._require()
        if end < start:
            return
        cs = rec.chunk_size
        rows = {r.chunk_index: r for r in self.db.chunks(rec.id)}
        pos = start
        while pos <= end:
            idx = pos // cs
            row = rows.get(idx)
            if row is None:
                raise ChunkMissing(f"Chunk {idx} of {rec.name} is not in the index")
            base = idx * cs
            last = min(end, base + row.size - 1)
            cached = self._cache.get((row.channel_id, row.message_id, row.chunk_index))
            if cached is not None:
                yield bytes(memoryview(cached)[pos - base:last - base + 1])
                pos = last + 1
                continue
            offsets = list(range((pos - base) // window * window, last - base + 1, window))
            pending: deque = deque()

            async def piece(o: int, row=row) -> bytes:
                n = min(window, row.size - o)
                blob = await self.call(self.transport.download_range(row.channel_id, row.message_id, o, n))
                if len(blob) != n:
                    raise IntegrityError(f"Chunk {row.chunk_index} returned {len(blob)} of {n} bytes")
                return await asyncio.to_thread(self.cipher.decrypt_slice, row.nonce, blob, o)

            try:
                it = iter(offsets)
                for o in it:
                    pending.append((o, asyncio.ensure_future(piece(o))))
                    if len(pending) >= ahead:
                        break
                while pending:
                    o, fut = pending.popleft()
                    data = await fut
                    nxt = next(it, None)
                    if nxt is not None:
                        pending.append((nxt, asyncio.ensure_future(piece(nxt))))
                    lo = max(0, pos - base - o)
                    hi = min(len(data), last - base - o + 1)
                    if hi > lo:
                        yield data[lo:hi]
            finally:
                for _, fut in pending:
                    fut.cancel()
            pos = last + 1

    async def read_bytes(self, rec: FileRecord, offset: int, size: int, read_ahead: int = 2) -> bytes:
        """Random-access read used by the local disk mount. Runs on the engine loop."""
        self._require()
        if offset >= rec.size or size <= 0:
            return b""
        end = min(rec.size, offset + size) - 1
        cs = rec.chunk_size
        rows = {r.chunk_index: r for r in self.db.chunks(rec.id)}
        first, last = offset // cs, end // cs
        for idx in range(first, last + 1):
            if idx not in rows:
                raise ChunkMissing(f"Chunk {idx} of {rec.name} is not in the index")
        datas = await asyncio.gather(*(self.get_chunk(rows[i]) for i in range(first, last + 1)))
        for idx in range(last + 1, min(last + 1 + read_ahead, self.chunk_count(rec))):
            row = rows.get(idx)
            key = (row.channel_id, row.message_id, row.chunk_index) if row else None
            if row and key not in self._cache and key not in self._inflight:
                asyncio.ensure_future(self.get_chunk(row)).add_done_callback(
                    lambda f: f.cancelled() or f.exception())
        out = bytearray()
        for i, data in zip(range(first, last + 1), datas):
            base = i * cs
            out += memoryview(data)[max(0, offset - base):min(len(data), end - base + 1)]
        return bytes(out)

    def chunk_count(self, rec: FileRecord) -> int:
        return (rec.size + rec.chunk_size - 1) // rec.chunk_size

    async def download_to(self, rec: FileRecord, dest: Path, job: Job) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".tdpart")
        sha = hashlib.sha256()
        f = await asyncio.to_thread(open, part, "wb")
        try:
            async for data in self.iter_chunks(rec, 0, self.chunk_count(rec) - 1):
                await job.checkpoint()
                await asyncio.to_thread(f.write, data)
                sha.update(data)
                job.add(len(data))
                self._emit(job)
        except BaseException:
            f.close()
            try:
                os.remove(part)
            except OSError:
                pass
            raise
        f.close()
        if rec.sha256 and sha.hexdigest() != rec.sha256:
            os.remove(part)
            raise IntegrityError(f"{rec.name}: checksum mismatch")
        os.replace(part, dest)

    def enqueue_download(self, file_id: int, dest: str, on_done: Optional[Callable[[str], None]] = None) -> Job:
        self._require()
        rec = self.db.get(file_id)
        if rec.is_dir:
            entries = self.db.walk_files(rec.id)
            total = sum(r.size for r, _ in entries if not r.is_dir)
        else:
            entries = []
            total = rec.size
        job = self.new_job("download", rec.name, total)
        job.retry = lambda: self.enqueue_download(file_id, dest, on_done)
        self.submit(self._download_job(job, rec, entries, Path(dest), on_done))
        return job

    async def _download_job(self, job: Job, rec: FileRecord, entries, dest: Path,
                            on_done: Optional[Callable[[str], None]]) -> None:
        async with self._file_slots:
            if job.cancelled:
                self._finish(job, "cancelled")
                return
            job.state = "running"
            self._emit(job, force=True)
            try:
                if rec.is_dir:
                    dest.mkdir(parents=True, exist_ok=True)
                    for child, rel in entries:
                        target = dest.joinpath(*rel.split("/"))
                        if child.is_dir:
                            target.mkdir(parents=True, exist_ok=True)
                        else:
                            await self.download_to(child, target, job)
                else:
                    await self.download_to(rec, dest, job)
                    self.db.touch(rec.id)
            except (JobCancelled, asyncio.CancelledError):
                self._finish(job, "cancelled")
                return
            except Exception as e:
                log.exception("Download failed")
                self._finish(job, "failed", str(e) or e.__class__.__name__)
                return
            job.result_path = str(dest)
            self._finish(job, "done")
            if on_done:
                on_done(str(dest))

    def local_copy(self, rec: FileRecord) -> Optional[Path]:
        for candidate in (rec.offline_path, str(self.base / "cache" / str(rec.id) / rec.name)):
            if candidate and os.path.exists(candidate) and os.path.getsize(candidate) == rec.size:
                return Path(candidate)
        return None

    def cache_path(self, rec: FileRecord) -> Path:
        return self.base / "cache" / str(rec.id) / rec.name

    def make_offline(self, file_id: int, on_done: Optional[Callable[[str], None]] = None) -> Optional[Job]:
        rec = self.db.get(file_id)
        dest = self.base / "offline" / f"{rec.id}_{rec.name}"

        def done(path: str) -> None:
            self.db.set_offline(file_id, path)
            if on_done:
                on_done(path)
        return self.enqueue_download(file_id, str(dest), done)

    def remove_offline(self, file_id: int) -> None:
        rec = self.db.get(file_id)
        if rec and rec.offline_path:
            try:
                os.remove(rec.offline_path)
            except OSError:
                pass
        self.db.set_offline(file_id, None)

    async def empty_trash(self) -> int:
        n = self.db.empty_trash()
        await self.process_deletes()
        return n

    async def purge(self, file_id: int) -> None:
        self.db.purge(file_id)
        await self.process_deletes()

    async def backup_index(self) -> None:
        self._require()
        if self.db.entry_count() == 0 and self.db.meta("restored_from") is None and \
                self.db.meta("had_files") is None:
            self._dirty = False
            return
        self.db.set_meta("had_files", "1")
        snap = self.base / "index.snapshot"
        await asyncio.to_thread(self.db.snapshot_to, snap)
        data = await asyncio.to_thread(snap.read_bytes)
        os.remove(snap)
        nonce, ct = self.cipher.encrypt(data, _INDEX_AAD)
        del data
        caption = (f"{BACKUP_TAG} v1 salt={self.vault.salt().hex()} iter={self.vault.iterations()} "
                   f"time={int(time.time())} files={self.db.entry_count()}")
        await self.transport.send_backup(nonce + ct, caption)
        self.db.set_meta("last_backup", str(time.time()))
        self._dirty = False

    async def send_journal(self, file_ids: list[int]) -> int:
        """Posts an encrypted note listing files and folders this device added, so other devices add them too."""
        self._require()
        entries = self.db.export_entries(file_ids, self.device_id())
        if not entries:
            return 0
        payload = json.dumps({"v": 1, "entries": entries}).encode("utf-8")
        nonce, ct = self.cipher.encrypt(payload, _JOURNAL_AAD)
        await self.transport.send_journal(nonce + ct, f"{JOURNAL_TAG} v1 n={len(entries)} time={int(time.time())}")
        self.db.mark_seen([e["uid"] for e in entries])
        return len(entries)

    async def announce_new(self, batch: int = 200) -> int:
        """Describes files and folders added on this computer to the phone and other computers.

        Without this, a device that loads another computer's index backup never sees what was added here."""
        self._require()
        ids = self.db.unannounced(self.device_id(), batch)
        if not ids:
            return 0
        sent = await self.send_journal(ids)
        self.db.mark_seen([f"{self.device_id()}-{i}" for i in ids])
        return sent

    async def import_journal(self) -> int:
        """Adds files and folders that other devices announced since the last check."""
        self._require()
        after = int(self.db.meta("journal_after", "0") or 0)
        added = 0
        last = after
        folders: set[str] = set()
        self.journal_skipped = 0
        for _round in range(25):
            notes = await self.transport.fetch_journal(JOURNAL_TAG, last)
            for msg_id, blob, _caption in notes:
                try:
                    data = self.cipher.decrypt(blob[:NONCE_SIZE], blob[NONCE_SIZE:], _JOURNAL_AAD)
                    entries = json.loads(data).get("entries", [])
                    count = self.db.import_entries(entries, self.device_id())
                    if count:
                        added += count
                        folders.update((e.get("folder") or "/").rstrip("/")
                                       + ("/" + e.get("name", "") if e.get("dir") else "") for e in entries)
                except Exception as e:
                    self.journal_skipped += 1
                    log.warning("Skipping unreadable note from another device %s: %s", msg_id, e)
                if msg_id > last:
                    last = msg_id
                    self.db.set_meta("journal_after", str(last))
            if len(notes) < JOURNAL_PAGE:
                break
        if added:
            log.info("Added %d item(s) from other devices", added)
            for listener in list(self.import_listeners):
                try:
                    listener(sorted(folders))
                except Exception:
                    log.exception("Import listener failed")
        return added

    def device_id(self) -> str:
        path = self.base / "device.id"
        if not path.exists():
            path.write_text(uuid.uuid4().hex[:12])
        return path.read_text().strip()

    async def refresh_index(self, password: Optional[str] = None) -> bool:
        """Read-only clients: replace the local index with the newest backup, using the key already unlocked."""
        self._require()
        found = await self.transport.fetch_latest_backup(BACKUP_TAG, known=self.db.meta("restored_from"))
        if not found:
            return False
        blob, caption = found
        stamp = re.search(r"time=(\d+)", caption)
        if not blob or (stamp and self.db.meta("restored_from") == stamp.group(1)):
            return False
        try:
            data = self.cipher.decrypt(blob[:NONCE_SIZE], blob[NONCE_SIZE:], _INDEX_AAD)
        except InvalidTag:
            m_salt = re.search(r"salt=([0-9a-f]+)", caption)
            m_iter = re.search(r"iter=(\d+)", caption)
            if not (password and m_salt and m_iter):
                raise WrongPassword("The index backup was made with a different password") from None
            salt = bytes.fromhex(m_salt.group(1))
            iterations = int(m_iter.group(1))
            key = await asyncio.to_thread(derive_key, password, salt, iterations)
            try:
                data = ChunkCipher(key).decrypt(blob[:NONCE_SIZE], blob[NONCE_SIZE:], _INDEX_AAD)
            except InvalidTag:
                raise WrongPassword("The index backup was made with a different password") from None
            if self.db.entry_count() and not await asyncio.to_thread(self._file_count, data, self.base / "index.probe"):
                return False
            await asyncio.to_thread(self.vault.create, password, salt, iterations)
            self.cipher = ChunkCipher(key)
        if self.db.entry_count() and not await asyncio.to_thread(self._file_count, data, self.base / "index.probe"):
            return False
        path = self.base / f"index-{int(time.time() * 1000)}.db"
        await asyncio.to_thread(path.write_bytes, data)
        db = Database(path)
        if stamp:
            db.set_meta("restored_from", stamp.group(1))
        old = self.db
        self.db = db
        self._cache.clear()
        (self.base / "index.current").write_text(path.name)
        if old is not None and old.path != path:
            try:
                old.close()
                os.remove(old.path)
            except OSError:
                pass
        return True

    async def find_backup(self) -> bool:
        """True when this Telegram account already has a TDrive index backup, so a new computer can load it."""
        transport = self.transport or self._bare_transport()
        return bool(await transport.backup_captions(BACKUP_TAG, limit=1))

    @staticmethod
    def _file_count(data: bytes, scratch: Path) -> int:
        scratch.write_bytes(data)
        try:
            conn = sqlite3.connect(str(scratch))
            try:
                row = conn.execute("SELECT COUNT(*) FROM files WHERE parent_id IS NOT NULL").fetchone()
                return int(row[0])
            finally:
                conn.close()
        except sqlite3.Error:
            return 0
        finally:
            scratch.unlink(missing_ok=True)

    async def restore_index(self, password: str) -> bool:
        """Returns True when the restored index is active now, False when it applies after a restart.

        Uses the newest backup the password opens that lists at least one file, so an empty index posted by a
        computer that started a fresh drive never hides the real one."""
        transport = self.transport or self._bare_transport()
        captions = await transport.backup_captions(BACKUP_TAG)
        if not captions:
            raise FileNotFoundError("No index backup was found in Saved Messages")
        def listed(caption: str) -> Optional[int]:
            m = re.search(r"files=(\d+)", caption)
            return int(m.group(1)) if m else None

        captions = [c for c in captions if listed(c[1]) != 0] + [c for c in captions if listed(c[1]) == 0][:1]
        keys: dict[tuple[str, int], bytes] = {}
        chosen = None
        fallback = None
        for ref, caption in captions[:6]:
            m_salt = re.search(r"salt=([0-9a-f]+)", caption)
            m_iter = re.search(r"iter=(\d+)", caption)
            if not (m_salt and m_iter):
                continue
            salt, iterations = bytes.fromhex(m_salt.group(1)), int(m_iter.group(1))
            if (m_salt.group(1), iterations) not in keys:
                keys[(m_salt.group(1), iterations)] = await asyncio.to_thread(derive_key, password, salt, iterations)
            key = keys[(m_salt.group(1), iterations)]
            try:
                blob = await transport.fetch_backup(ref)
                data = ChunkCipher(key).decrypt(blob[:NONCE_SIZE], blob[NONCE_SIZE:], _INDEX_AAD)
            except (InvalidTag, FileNotFoundError):
                continue
            found = (data, salt, iterations, key)
            if fallback is None:
                fallback = found
            if listed(caption) or await asyncio.to_thread(self._file_count, data, self.base / "index.probe"):
                chosen = found
                break
        chosen = chosen or fallback
        if chosen is None:
            raise WrongPassword("The password does not match the backup")
        data, salt, iterations, key = chosen
        (self.base / "index.db.restored").write_bytes(data)
        if self.db is None:
            await asyncio.to_thread(self.vault.create, password, salt, iterations)
            self.cipher = ChunkCipher(key)
            return True
        staged = Vault(self.base / "vault.json.restored")
        await asyncio.to_thread(staged.create, password, salt, iterations)
        return False

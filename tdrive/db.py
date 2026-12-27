import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator, Optional

from .categories import category_of
from .categories import extensions as category_extensions
from .config import CHUNK_SIZE, SAVED_MESSAGES, Target

ROOT_ID = 1

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id INTEGER,
    name TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT,
    is_dir INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    modified_at REAL NOT NULL,
    accessed_at REAL,
    mime TEXT,
    chunk_size INTEGER NOT NULL DEFAULT 20971520,
    status TEXT NOT NULL DEFAULT 'ready',
    trashed_at REAL,
    trash_root INTEGER NOT NULL DEFAULT 0,
    offline_path TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_files_live_name
    ON files(parent_id, name) WHERE trashed_at IS NULL AND status = 'ready';
CREATE INDEX IF NOT EXISTS ix_files_parent ON files(parent_id);
CREATE INDEX IF NOT EXISTS ix_files_trash ON files(trash_root, trashed_at);
CREATE TABLE IF NOT EXISTS chunks(
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    telegram_message_id INTEGER NOT NULL,
    nonce BLOB NOT NULL,
    channel_id INTEGER NOT NULL,
    size INTEGER NOT NULL,
    PRIMARY KEY(file_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS ix_chunks_message ON chunks(channel_id, telegram_message_id);
CREATE TABLE IF NOT EXISTS pending_deletes(
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    PRIMARY KEY(channel_id, message_id)
);
CREATE TABLE IF NOT EXISTS thumbnails(
    file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    data BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS journal_seen(uid TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS uploads(
    file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    source_path TEXT NOT NULL,
    source_size INTEGER NOT NULL,
    source_mtime REAL NOT NULL,
    origin TEXT NOT NULL
);
"""


@dataclass
class PendingUpload:
    file_id: int
    parent_id: int
    name: str
    source_path: str
    source_size: int
    source_mtime: float
    origin: str

    def source_unchanged(self) -> bool:
        try:
            st = os.stat(self.source_path)
        except OSError:
            return False
        return st.st_size == self.source_size and abs(st.st_mtime - self.source_mtime) < 0.001

_SUBTREE = """
WITH RECURSIVE sub(id) AS (
    SELECT ? UNION ALL SELECT f.id FROM files f JOIN sub ON f.parent_id = sub.id
)
"""

_LIVE = "status = 'ready' AND trashed_at IS NULL"


@dataclass
class FileRecord:
    id: int
    parent_id: Optional[int]
    name: str
    size: int
    sha256: Optional[str]
    is_dir: bool
    created_at: float
    modified_at: float
    accessed_at: Optional[float]
    mime: Optional[str]
    chunk_size: int
    status: str
    trashed_at: Optional[float]
    trash_root: bool
    offline_path: Optional[str]
    broken: bool = False
    starred: bool = False

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "FileRecord":
        return cls(row["id"], row["parent_id"], row["name"], row["size"], row["sha256"], bool(row["is_dir"]),
                   row["created_at"], row["modified_at"], row["accessed_at"], row["mime"], row["chunk_size"],
                   row["status"], row["trashed_at"], bool(row["trash_root"]), row["offline_path"],
                   bool(row["broken"]) if "broken" in row.keys() else False,
                   bool(row["starred"]) if "starred" in row.keys() else False)


@dataclass
class ChunkRecord:
    file_id: int
    chunk_index: int
    message_id: int
    nonce: bytes
    channel_id: int
    size: int


class NameConflict(Exception):
    pass


def validate_name(name: str) -> str:
    name = name.strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise ValueError(f"Invalid name: {name!r}")
    return name


def split_name(name: str) -> tuple[str, str]:
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        return name, ""
    return stem, "." + ext


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._local = threading.local()
        self._write_lock = threading.RLock()
        self._listeners: list[Callable[[], None]] = []
        self._depth = 0
        if path.exists() and not self.healthy():
            self.repair()
        c = self.conn()
        c.executescript(SCHEMA)
        columns = {r[1] for r in c.execute("PRAGMA table_info(files)").fetchall()}
        if "broken" not in columns:
            c.execute("ALTER TABLE files ADD COLUMN broken INTEGER NOT NULL DEFAULT 0")
        if "starred" not in columns:
            c.execute("ALTER TABLE files ADD COLUMN starred INTEGER NOT NULL DEFAULT 0")
        if not c.execute("SELECT 1 FROM files WHERE id = ?", (ROOT_ID,)).fetchone():
            now = time.time()
            c.execute("INSERT INTO files(id, parent_id, name, is_dir, created_at, modified_at) VALUES (?, NULL, '', 1, ?, ?)",
                      (ROOT_ID, now, now))

    def healthy(self) -> bool:
        try:
            return self.conn().execute("PRAGMA quick_check").fetchone()[0] == "ok"
        except sqlite3.DatabaseError:
            return False

    def _close_local(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    def repair(self) -> None:
        """Rebuilds a damaged index into a fresh file. The damaged files are kept next to it with a .damaged suffix."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        fresh = self.path.with_name(self.path.name + ".repaired")
        if fresh.exists():
            fresh.unlink()
        self._close_local()
        src = sqlite3.connect(str(self.path))
        dst = sqlite3.connect(str(fresh))
        try:
            dst.executescript(SCHEMA)
            tables = [r[0] for r in src.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            for table in tables:
                cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
                have = {r[1] for r in dst.execute(f"PRAGMA table_info({table})")}
                if not have:
                    continue
                for col in cols:
                    if col not in have:
                        dst.execute(f"ALTER TABLE {table} ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
                names = ", ".join(cols)
                marks = ", ".join("?" for _ in cols)
                try:
                    rows = src.execute(f"SELECT {names} FROM {table} NOT INDEXED").fetchall()
                except sqlite3.DatabaseError:
                    rows = []
                    for rowid in range(1, (src.execute(f"SELECT max(rowid) FROM {table} NOT INDEXED").fetchone()[0] or 0) + 1):
                        try:
                            row = src.execute(f"SELECT {names} FROM {table} NOT INDEXED WHERE rowid = ?", (rowid,)).fetchone()
                        except sqlite3.DatabaseError:
                            continue
                        if row:
                            rows.append(row)
                dst.executemany(f"INSERT OR IGNORE INTO {table}({names}) VALUES ({marks})", rows)
            try:
                for name, seq in src.execute("SELECT name, seq FROM sqlite_sequence").fetchall():
                    dst.execute("UPDATE sqlite_sequence SET seq = max(seq, ?) WHERE name = ?", (seq, name))
                    dst.execute("INSERT INTO sqlite_sequence(name, seq) SELECT ?, ? WHERE changes() = 0", (name, seq))
            except sqlite3.DatabaseError:
                pass
            dst.commit()
        finally:
            src.close()
            dst.close()
        check = sqlite3.connect(str(fresh))
        ok = check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        check.close()
        if not ok:
            fresh.unlink()
            raise sqlite3.DatabaseError("The local file index is damaged and could not be repaired automatically")
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(self.path) + suffix)
            if p.exists():
                os.replace(p, Path(f"{self.path}{suffix}.damaged-{stamp}"))
        os.replace(fresh, self.path)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(str(self.path), timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.conn = c
        return c

    def add_listener(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            c = self.conn()
            outer = self._depth == 0
            if outer:
                c.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield c
            except BaseException:
                self._depth -= 1
                if outer:
                    c.execute("ROLLBACK")
                raise
            self._depth -= 1
            if outer:
                c.execute("COMMIT")
        if outer:
            for fn in list(self._listeners):
                try:
                    fn()
                except Exception:
                    pass

    def _one(self, sql: str, args=()) -> Optional[FileRecord]:
        row = self.conn().execute(sql, args).fetchone()
        return FileRecord.from_row(row) if row else None

    def _many(self, sql: str, args=()) -> list[FileRecord]:
        return [FileRecord.from_row(r) for r in self.conn().execute(sql, args).fetchall()]

    def get(self, file_id: int) -> Optional[FileRecord]:
        return self._one("SELECT * FROM files WHERE id = ?", (file_id,))

    def children(self, parent_id: int) -> list[FileRecord]:
        return self._many(f"SELECT * FROM files WHERE parent_id = ? AND {_LIVE} "
                          "ORDER BY is_dir DESC, name COLLATE NOCASE", (parent_id,))

    def child_by_name(self, parent_id: int, name: str) -> Optional[FileRecord]:
        return self._one(f"SELECT * FROM files WHERE parent_id = ? AND name = ? AND {_LIVE}", (parent_id, name))

    def resolve_path(self, path: str) -> Optional[FileRecord]:
        rec = self.get(ROOT_ID)
        for part in [p for p in path.replace("\\", "/").split("/") if p]:
            if rec is None or not rec.is_dir:
                return None
            rec = self.child_by_name(rec.id, part)
        return rec

    def path_of(self, file_id: int) -> str:
        parts = []
        rec = self.get(file_id)
        while rec is not None and rec.id != ROOT_ID:
            parts.append(rec.name)
            rec = self.get(rec.parent_id) if rec.parent_id is not None else None
        return "/" + "/".join(reversed(parts))

    def ancestors(self, file_id: int) -> list[FileRecord]:
        chain = []
        rec = self.get(file_id)
        while rec is not None:
            chain.append(rec)
            rec = self.get(rec.parent_id) if rec.parent_id is not None else None
        return list(reversed(chain))

    def is_descendant(self, file_id: int, ancestor_id: int) -> bool:
        return any(a.id == ancestor_id for a in self.ancestors(file_id))

    def unique_name(self, parent_id: int, name: str) -> str:
        if not self.child_by_name(parent_id, name):
            return name
        stem, ext = split_name(name)
        n = 1
        while self.child_by_name(parent_id, f"{stem} ({n}){ext}"):
            n += 1
        return f"{stem} ({n}){ext}"

    def mkdir(self, parent_id: int, name: str, exist_ok: bool = False) -> int:
        name = validate_name(name)
        with self.tx() as c:
            existing = self.child_by_name(parent_id, name)
            if existing:
                if exist_ok and existing.is_dir:
                    return existing.id
                raise NameConflict(name)
            now = time.time()
            cur = c.execute("INSERT INTO files(parent_id, name, is_dir, created_at, modified_at) VALUES (?, ?, 1, ?, ?)",
                            (parent_id, name, now, now))
            return cur.lastrowid

    def create_pending_file(self, parent_id: int, name: str, mime: Optional[str], chunk_size: int = CHUNK_SIZE) -> int:
        name = validate_name(name)
        with self.tx() as c:
            now = time.time()
            cur = c.execute("INSERT INTO files(parent_id, name, is_dir, created_at, modified_at, mime, chunk_size, status) "
                            "VALUES (?, ?, 0, ?, ?, ?, ?, 'uploading')", (parent_id, name, now, now, mime, chunk_size))
            return cur.lastrowid

    def add_chunk(self, file_id: int, index: int, message_id: int, nonce: bytes, channel_id: int, size: int) -> None:
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO chunks(file_id, chunk_index, telegram_message_id, nonce, channel_id, size) "
                      "VALUES (?, ?, ?, ?, ?, ?)", (file_id, index, message_id, nonce, channel_id, size))

    def drop_chunk(self, file_id: int, index: int) -> None:
        with self.tx() as c:
            row = c.execute("SELECT channel_id, telegram_message_id FROM chunks WHERE file_id = ? AND chunk_index = ?",
                            (file_id, index)).fetchone()
            if row is None:
                return
            c.execute("DELETE FROM chunks WHERE file_id = ? AND chunk_index = ?", (file_id, index))
            if not c.execute("SELECT 1 FROM chunks WHERE channel_id = ? AND telegram_message_id = ? LIMIT 1",
                             (row[0], row[1])).fetchone():
                c.execute("INSERT OR IGNORE INTO pending_deletes(channel_id, message_id) VALUES (?, ?)",
                          (row[0], row[1]))

    def chunks(self, file_id: int) -> list[ChunkRecord]:
        rows = self.conn().execute("SELECT * FROM chunks WHERE file_id = ? ORDER BY chunk_index", (file_id,)).fetchall()
        return [ChunkRecord(r["file_id"], r["chunk_index"], r["telegram_message_id"], bytes(r["nonce"]),
                            r["channel_id"], r["size"]) for r in rows]

    def finalize_file(self, file_id: int, size: int, sha256: str, replace: bool) -> FileRecord:
        with self.tx() as c:
            rec = self.get(file_id)
            existing = self.child_by_name(rec.parent_id, rec.name)
            name = rec.name
            if existing and existing.id != file_id:
                if replace and not existing.is_dir:
                    self._purge_locked(c, existing.id)
                else:
                    name = self.unique_name(rec.parent_id, rec.name)
            c.execute("UPDATE files SET status = 'ready', size = ?, sha256 = ?, name = ?, modified_at = ?, accessed_at = ? "
                      "WHERE id = ?", (size, sha256, name, time.time(), time.time(), file_id))
            return self.get(file_id)

    def abort_file(self, file_id: int) -> None:
        with self.tx() as c:
            self._purge_locked(c, file_id)

    def cleanup_incomplete(self) -> int:
        """Aborts unfinished uploads that cannot be resumed; keeps those whose source file is unchanged."""
        keep = {p.file_id for p in self.pending_uploads() if p.source_unchanged()}
        ids = [r[0] for r in self.conn().execute("SELECT id FROM files WHERE status != 'ready'").fetchall()]
        aborted = 0
        for fid in ids:
            if fid not in keep:
                self.abort_file(fid)
                aborted += 1
        return aborted

    def register_upload(self, file_id: int, source_path: str, origin: str) -> None:
        st = os.stat(source_path)
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO uploads(file_id, source_path, source_size, source_mtime, origin) "
                      "VALUES (?, ?, ?, ?, ?)", (file_id, source_path, st.st_size, st.st_mtime, origin))

    def clear_upload(self, file_id: int) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM uploads WHERE file_id = ?", (file_id,))

    def pending_uploads(self, origin: Optional[str] = None) -> list[PendingUpload]:
        sql = ("SELECT u.file_id, f.parent_id, f.name, u.source_path, u.source_size, u.source_mtime, u.origin "
               "FROM uploads u JOIN files f ON f.id = u.file_id WHERE f.status != 'ready'")
        args: tuple = ()
        if origin:
            sql += " AND u.origin = ?"
            args = (origin,)
        return [PendingUpload(*r) for r in self.conn().execute(sql + " ORDER BY u.file_id", args).fetchall()]

    def pending_upload(self, file_id: int) -> Optional[PendingUpload]:
        return next((p for p in self.pending_uploads() if p.file_id == file_id), None)

    def pending_by_source(self, source_path: str) -> Optional[PendingUpload]:
        return next((p for p in self.pending_uploads() if p.source_path == source_path), None)

    def rename(self, file_id: int, new_name: str) -> None:
        new_name = validate_name(new_name)
        with self.tx() as c:
            rec = self.get(file_id)
            if rec is None or rec.id == ROOT_ID:
                raise ValueError("Cannot rename this item")
            other = self.child_by_name(rec.parent_id, new_name)
            if other and other.id != file_id:
                raise NameConflict(new_name)
            c.execute("UPDATE files SET name = ?, modified_at = ? WHERE id = ?", (new_name, time.time(), file_id))

    def move(self, file_id: int, new_parent_id: int, new_name: Optional[str] = None) -> None:
        with self.tx() as c:
            rec = self.get(file_id)
            name = validate_name(new_name or rec.name)
            if rec.id == ROOT_ID or self.is_descendant(new_parent_id, file_id):
                raise ValueError("Cannot move a folder into itself")
            other = self.child_by_name(new_parent_id, name)
            if other and other.id != file_id:
                raise NameConflict(name)
            c.execute("UPDATE files SET parent_id = ?, name = ?, modified_at = ? WHERE id = ?",
                      (new_parent_id, name, time.time(), file_id))

    def copy(self, file_id: int, new_parent_id: int, new_name: str) -> int:
        with self.tx() as c:
            src = self.get(file_id)
            if self.is_descendant(new_parent_id, file_id):
                raise ValueError("Cannot copy a folder into itself")
            return self._copy_locked(c, src, new_parent_id, validate_name(new_name))

    def _copy_locked(self, c: sqlite3.Connection, src: FileRecord, parent_id: int, name: str) -> int:
        now = time.time()
        cur = c.execute("INSERT INTO files(parent_id, name, size, sha256, is_dir, created_at, modified_at, mime, chunk_size) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (parent_id, name, src.size, src.sha256, int(src.is_dir), now, now, src.mime, src.chunk_size))
        new_id = cur.lastrowid
        if src.is_dir:
            for child in self.children(src.id):
                self._copy_locked(c, child, new_id, child.name)
        else:
            c.execute("INSERT INTO chunks(file_id, chunk_index, telegram_message_id, nonce, channel_id, size) "
                      "SELECT ?, chunk_index, telegram_message_id, nonce, channel_id, size FROM chunks WHERE file_id = ?",
                      (new_id, src.id))
            c.execute("INSERT OR IGNORE INTO thumbnails(file_id, data) SELECT ?, data FROM thumbnails WHERE file_id = ?",
                      (new_id, src.id))
        return new_id

    def trash(self, file_id: int) -> None:
        if file_id == ROOT_ID:
            raise ValueError("Cannot trash the root folder")
        with self.tx() as c:
            now = time.time()
            c.execute(_SUBTREE + "UPDATE files SET trashed_at = ? WHERE id IN (SELECT id FROM sub) AND trashed_at IS NULL",
                      (file_id, now))
            c.execute("UPDATE files SET trash_root = 1 WHERE id = ?", (file_id,))

    def restore(self, file_id: int) -> None:
        with self.tx() as c:
            rec = self.get(file_id)
            parent = self.get(rec.parent_id)
            parent_id = rec.parent_id if parent and parent.trashed_at is None else ROOT_ID
            name = self.unique_name(parent_id, rec.name)
            c.execute("UPDATE files SET parent_id = ?, name = ? WHERE id = ?", (parent_id, name, file_id))
            c.execute(_SUBTREE + "UPDATE files SET trashed_at = NULL, trash_root = 0 WHERE id IN (SELECT id FROM sub)",
                      (file_id,))

    def purge(self, file_id: int) -> None:
        with self.tx() as c:
            self._purge_locked(c, file_id)

    def _purge_locked(self, c: sqlite3.Connection, file_id: int) -> None:
        msgs = c.execute(_SUBTREE + "SELECT DISTINCT channel_id, telegram_message_id FROM chunks "
                         "WHERE file_id IN (SELECT id FROM sub)", (file_id,)).fetchall()
        c.execute(_SUBTREE + "DELETE FROM files WHERE id IN (SELECT id FROM sub)", (file_id,))
        for channel_id, message_id in msgs:
            still_used = c.execute("SELECT 1 FROM chunks WHERE channel_id = ? AND telegram_message_id = ? LIMIT 1",
                                   (channel_id, message_id)).fetchone()
            if not still_used:
                c.execute("INSERT OR IGNORE INTO pending_deletes(channel_id, message_id) VALUES (?, ?)",
                          (channel_id, message_id))

    def empty_trash(self, older_than: Optional[float] = None) -> int:
        sql = "SELECT id FROM files WHERE trash_root = 1 AND trashed_at IS NOT NULL"
        args: tuple = ()
        if older_than is not None:
            sql += " AND trashed_at < ?"
            args = (older_than,)
        ids = [r[0] for r in self.conn().execute(sql, args).fetchall()]
        with self.tx() as c:
            for fid in ids:
                self._purge_locked(c, fid)
        return len(ids)

    def list_trash(self) -> list[FileRecord]:
        return self._many("SELECT * FROM files WHERE trash_root = 1 AND trashed_at IS NOT NULL ORDER BY trashed_at DESC")

    def list_recent(self, limit: int = 60) -> list[FileRecord]:
        return self._many(f"SELECT * FROM files WHERE is_dir = 0 AND {_LIVE} "
                          "ORDER BY COALESCE(accessed_at, modified_at) DESC LIMIT ?", (limit,))

    def set_starred(self, file_ids: list[int], starred: bool) -> None:
        with self.tx() as c:
            c.executemany("UPDATE files SET starred = ? WHERE id = ?", [(int(starred), i) for i in file_ids])

    def list_starred(self) -> list[FileRecord]:
        return self._many(f"SELECT * FROM files WHERE starred = 1 AND {_LIVE} ORDER BY is_dir DESC, name COLLATE NOCASE")

    def folders(self) -> list[FileRecord]:
        return self._many(f"SELECT * FROM files WHERE is_dir = 1 AND {_LIVE} ORDER BY name COLLATE NOCASE")

    def list_offline(self) -> list[FileRecord]:
        return self._many(f"SELECT * FROM files WHERE offline_path IS NOT NULL AND {_LIVE} ORDER BY name COLLATE NOCASE")

    def search(self, query: str, limit: int = 300) -> list[FileRecord]:
        q = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return self._many(f"SELECT * FROM files WHERE id != ? AND {_LIVE} AND name LIKE ? ESCAPE '\\' "
                          "ORDER BY is_dir DESC, COALESCE(accessed_at, modified_at) DESC LIMIT ?", (ROOT_ID, q, limit))

    def list_category(self, key: str) -> list[FileRecord]:
        exts = sorted(category_extensions(key))
        if not exts:
            return []
        clause = " OR ".join("LOWER(name) LIKE ?" for _ in exts)
        return self._many(f"SELECT * FROM files WHERE is_dir = 0 AND {_LIVE} AND ({clause}) "
                          "ORDER BY modified_at DESC", tuple(f"%.{e}" for e in exts))

    def category_usage(self) -> dict[str, tuple[int, int]]:
        usage: dict[str, list[int]] = {}
        for name, size in self.conn().execute(f"SELECT name, size FROM files WHERE is_dir = 0 AND {_LIVE}"):
            key = category_of(name)
            if key:
                entry = usage.setdefault(key, [0, 0])
                entry[0] += 1
                entry[1] += size
        return {k: (v[0], v[1]) for k, v in usage.items()}

    def walk_files(self, folder_id: int) -> list[tuple[FileRecord, str]]:
        out = []

        def visit(fid: int, prefix: str):
            for child in self.children(fid):
                rel = f"{prefix}{child.name}"
                if child.is_dir:
                    out.append((child, rel))
                    visit(child.id, rel + "/")
                else:
                    out.append((child, rel))
        visit(folder_id, "")
        return out

    def entry_count(self) -> int:
        return int(self.conn().execute("SELECT COUNT(*) FROM files WHERE parent_id IS NOT NULL").fetchone()[0])

    def usage(self) -> tuple[int, int]:
        row = self.conn().execute("SELECT COALESCE(SUM(size), 0), COUNT(*) FROM files WHERE is_dir = 0 AND status = 'ready'").fetchone()
        return int(row[0]), int(row[1])

    def touch(self, file_id: int) -> None:
        with self.tx() as c:
            c.execute("UPDATE files SET accessed_at = ? WHERE id = ?", (time.time(), file_id))

    def set_offline(self, file_id: int, path: Optional[str]) -> None:
        with self.tx() as c:
            c.execute("UPDATE files SET offline_path = ? WHERE id = ?", (path, file_id))

    def set_thumbnail(self, file_id: int, data: bytes) -> None:
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO thumbnails(file_id, data) VALUES (?, ?)", (file_id, data))

    def thumbnail(self, file_id: int) -> Optional[bytes]:
        row = self.conn().execute("SELECT data FROM thumbnails WHERE file_id = ?", (file_id,)).fetchone()
        return bytes(row[0]) if row else None

    def pending_deletes(self, limit: int = 500) -> list[tuple[int, int]]:
        rows = self.conn().execute("SELECT channel_id, message_id FROM pending_deletes LIMIT ?", (limit,)).fetchall()
        return [(r[0], r[1]) for r in rows]

    def clear_pending(self, items: list[tuple[int, int]]) -> None:
        with self._write_lock:
            c = self.conn()
            c.execute("BEGIN IMMEDIATE")
            c.executemany("DELETE FROM pending_deletes WHERE channel_id = ? AND message_id = ?", items)
            c.execute("COMMIT")

    def chunk_refs(self) -> list[tuple[int, int, int]]:
        rows = self.conn().execute("SELECT k.file_id, k.channel_id, k.telegram_message_id FROM chunks k "
                                   "JOIN files f ON f.id = k.file_id WHERE f.status = 'ready'").fetchall()
        return [(r[0], r[1], r[2]) for r in rows]

    def set_check_results(self, broken_ids: set[int]) -> None:
        with self.tx() as c:
            c.execute("UPDATE files SET broken = 0 WHERE broken = 1")
            c.executemany("UPDATE files SET broken = 1 WHERE id = ?", [(i,) for i in broken_ids])

    def mark_broken_message(self, channel_id: int, message_id: int) -> list[int]:
        with self.tx() as c:
            ids = [r[0] for r in c.execute("SELECT DISTINCT file_id FROM chunks WHERE channel_id = ? AND "
                                           "telegram_message_id = ?", (channel_id, message_id)).fetchall()]
            c.executemany("UPDATE files SET broken = 1 WHERE id = ?", [(i,) for i in ids])
        return ids

    def broken_files(self) -> list[FileRecord]:
        return self._many(f"SELECT * FROM files WHERE broken = 1 AND {_LIVE} ORDER BY name COLLATE NOCASE")

    def channel_usage(self) -> dict[int, int]:
        rows = self.conn().execute("SELECT channel_id, COUNT(*) FROM chunks GROUP BY channel_id").fetchall()
        return {r[0]: r[1] for r in rows}

    def mkdirs(self, path: str) -> int:
        """Creates every missing folder of a /-separated path below the root and returns the last one.

        Where a file already uses a folder's name, the folder is made as "name (folder)" next to it."""
        folder = ROOT_ID
        for part in [p for p in path.split("/") if p]:
            folder = self._folder_named(folder, part)
        return folder

    def _folder_named(self, parent_id: int, name: str) -> int:
        name = validate_name(name)
        for candidate in (name, f"{name} (folder)"):
            existing = self.child_by_name(parent_id, candidate)
            if existing is None:
                return self.mkdir(parent_id, candidate)
            if existing.is_dir:
                return existing.id
        return self.mkdir(parent_id, self.unique_name(parent_id, f"{name} (folder)"))

    def export_entries(self, file_ids: list[int], uid_prefix: str) -> list[dict]:
        """Describes files and folders so another copy of the index can add them (see import_entries)."""
        import base64

        out = []
        for fid in file_ids:
            rec = self.get(fid)
            if rec is None or rec.status != "ready":
                continue
            entry = {"uid": f"{uid_prefix}-{fid}", "folder": self.path_of(rec.parent_id) if rec.parent_id else "/",
                     "name": rec.name, "dir": rec.is_dir, "created": rec.created_at, "modified": rec.modified_at}
            if not rec.is_dir:
                entry.update(size=rec.size, sha256=rec.sha256, mime=rec.mime, chunk_size=rec.chunk_size,
                             chunks=[[c.chunk_index, c.message_id, c.nonce.hex(), c.channel_id, c.size]
                                     for c in self.chunks(fid)])
                thumb = self.thumbnail(fid)
                if thumb:
                    entry["thumb"] = base64.b64encode(thumb).decode("ascii")
            out.append(entry)
        return out

    def mark_seen(self, uids: list[str]) -> None:
        with self.tx() as c:
            c.executemany("INSERT OR IGNORE INTO journal_seen(uid) VALUES (?)", [(u,) for u in uids])

    def unannounced(self, uid_prefix: str, limit: int = 200) -> list[int]:
        """Live files and folders this device has not yet described to other devices, parents first."""
        rows = self.conn().execute(
            f"SELECT id FROM files WHERE {_LIVE} AND parent_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM journal_seen WHERE uid = ? || '-' || files.id) ORDER BY id",
            (uid_prefix,)).fetchall()
        out = []
        for (fid,) in rows:
            if all(a.trashed_at is None for a in self.ancestors(fid)):
                out.append(fid)
                if len(out) >= limit:
                    break
        return out

    def import_entries(self, entries: list[dict], own_prefix: Optional[str] = None) -> int:
        """Adds files and folders made on another device. Entries already present are skipped.

        With own_prefix, the rows created here are marked as already announced, so they are not echoed back."""
        added = 0
        for e in entries:
            uid = e.get("uid")
            if not uid or self.conn().execute("SELECT 1 FROM journal_seen WHERE uid = ?", (uid,)).fetchone():
                continue
            chunks = e.get("chunks") or []
            if chunks and self.conn().execute(
                    "SELECT 1 FROM chunks WHERE channel_id = ? AND telegram_message_id = ? LIMIT 1",
                    (chunks[0][3], chunks[0][1])).fetchone():
                self.mark_seen([uid])
                continue
            try:
                if self._import_one(e, uid, chunks, own_prefix):
                    added += 1
            except Exception as exc:
                log.warning("Skipped an item from another device (%s): %s", e.get("name"), exc)
                self.mark_seen([uid])
        return added

    def _import_one(self, e: dict, uid: str, chunks: list, own_prefix: Optional[str]) -> bool:
        import base64

        with self.tx() as c:
            parent = self.mkdirs(e.get("folder") or "/")
            if e.get("dir"):
                existing = self.child_by_name(parent, validate_name(e["name"]))
                fid = self._folder_named(parent, e["name"])
                c.execute("INSERT OR IGNORE INTO journal_seen(uid) VALUES (?)", (uid,))
                if existing is not None and existing.id == fid:
                    return False
            else:
                name = self.unique_name(parent, validate_name(e["name"]))
                cur = c.execute(
                    "INSERT INTO files(parent_id, name, size, sha256, is_dir, created_at, modified_at, mime, "
                    "chunk_size, status) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, 'ready')",
                    (parent, name, e.get("size", 0), e.get("sha256"), e.get("created", time.time()),
                     e.get("modified", time.time()), e.get("mime"), e.get("chunk_size", CHUNK_SIZE)))
                fid = cur.lastrowid
                c.executemany(
                    "INSERT INTO chunks(file_id, chunk_index, telegram_message_id, nonce, channel_id, size) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    [(fid, ch[0], ch[1], bytes.fromhex(ch[2]), ch[3], ch[4]) for ch in chunks])
                if e.get("thumb"):
                    c.execute("INSERT OR REPLACE INTO thumbnails(file_id, data) VALUES (?, ?)",
                              (fid, base64.b64decode(e["thumb"])))
            c.execute("INSERT OR IGNORE INTO journal_seen(uid) VALUES (?)", (uid,))
            if own_prefix:
                c.execute("INSERT OR IGNORE INTO journal_seen(uid) VALUES (?)", (f"{own_prefix}-{fid}",))
        return True

    def meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        row = self.conn().execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._write_lock:
            self.conn().execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))

    def targets(self) -> list[Target]:
        raw = self.meta("targets")
        if not raw:
            return [Target(SAVED_MESSAGES)]
        return [Target(**t) for t in json.loads(raw)]

    def set_targets(self, targets: list[Target]) -> None:
        self.set_meta("targets", json.dumps([t.__dict__ for t in targets]))

    def snapshot_to(self, dest: Path) -> None:
        if dest.exists():
            os.remove(dest)
        target = sqlite3.connect(str(dest))
        try:
            self.conn().backup(target)
        finally:
            target.close()

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

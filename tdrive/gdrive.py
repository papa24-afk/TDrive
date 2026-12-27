"""Moves files from a Google Drive account into TDrive.

Each file is streamed from Google, checked against Google's MD5, stored in TDrive and only then moved to the
Google Drive trash. Progress is kept in google_moved.json so an interrupted move continues where it stopped.
"""
import asyncio
import base64
import hashlib
import http.server
import json
import logging
import re
import secrets
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator, Callable, Optional

import httpx

log = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/drive"
API = "https://www.googleapis.com/drive/v3"
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
FOLDER = "application/vnd.google-apps.folder"
NATIVE_PREFIX = "application/vnd.google-apps."
DEST_ROOT = "Google Drive"
TRASH_URL = "https://drive.google.com/drive/trash"


class GoogleError(Exception):
    pass


class NotConnected(GoogleError):
    pass


EXPORTS = {
    "application/vnd.google-apps.document":
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    "application/vnd.google-apps.spreadsheet":
        ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
    "application/vnd.google-apps.presentation":
        ("application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx"),
    "application/vnd.google-apps.drawing": ("application/pdf", ".pdf"),
}


def parse_link(url: str) -> tuple[str, str]:
    """The file or folder id and resource key in a Google Drive share link, or ValueError."""
    import re

    text = (url or "").strip()
    parsed = urllib.parse.urlparse(text if "://" in text else "https://" + text)
    query = urllib.parse.parse_qs(parsed.query)
    key = (query.get("resourcekey") or [""])[0]
    host = parsed.netloc.lower()
    if host and not (host.endswith("drive.google.com") or host.endswith("docs.google.com")):
        raise ValueError("That is not a Google Drive link")
    m = re.search(r"/(?:folders|file/d|d)/([A-Za-z0-9_-]{10,})", parsed.path)
    if m:
        return m.group(1), key
    if query.get("id"):
        return query["id"][0], key
    if re.fullmatch(r"[A-Za-z0-9_-]{20,}", text):
        return text, ""
    raise ValueError("Couldn't find a file or folder in that link. Copy the link from Google Drive's Share button.")


def _safe_name(name: str) -> str:
    name = (name or "").replace("/", "_").replace("\\", "_").replace("\x00", "").strip()
    return name if name not in ("", ".", "..") else "Untitled"


class GoogleAuth:
    """OAuth for a desktop client the user created in their own Google Cloud project."""

    def __init__(self, base: Path):
        self.client_path = base / "google_client.json"
        self.token_path = base / "google_token.json"
        self._token: dict = {}
        self._lock = asyncio.Lock()
        if self.token_path.exists():
            try:
                self._token = json.loads(self.token_path.read_text("utf-8"))
            except Exception:
                self._token = {}

    @staticmethod
    def parse_client(data: dict) -> dict:
        section = data.get("installed") or data.get("web") or data
        if not section.get("client_id") or not section.get("client_secret"):
            raise GoogleError("That file is not an OAuth client file. Download it from Credentials > OAuth 2.0 "
                              "Client IDs (type: Desktop app).")
        return {"client_id": section["client_id"], "client_secret": section["client_secret"]}

    def has_client(self) -> bool:
        return self.client_path.exists()

    def set_client(self, path: str) -> None:
        data = json.loads(Path(path).read_text("utf-8"))
        client = self.parse_client(data)
        self.client_path.write_text(json.dumps(client), "utf-8")

    def client(self) -> dict:
        if not self.client_path.exists():
            raise NotConnected("No Google client file has been added yet.")
        return self.parse_client(json.loads(self.client_path.read_text("utf-8")))

    @property
    def connected(self) -> bool:
        return bool(self._token.get("refresh_token"))

    def disconnect(self) -> None:
        self._token = {}
        self.token_path.unlink(missing_ok=True)

    def _save(self) -> None:
        self.token_path.write_text(json.dumps(self._token), "utf-8")

    def authorize(self, open_url: Callable[[str], object] = webbrowser.open, timeout: float = 600,
                  cancel: Optional[threading.Event] = None) -> None:
        """Blocking: opens Google sign-in in the browser and waits for the redirect to a local port."""
        client = self.client()
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(16)
        result: dict = {}
        done = threading.Event()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if "code" not in query and "error" not in query:
                    self.send_response(404)
                    self.end_headers()
                    return
                result.update({k: v[0] for k, v in query.items()})
                ok = "code" in query and query.get("state", [""])[0] == state
                body = ("<h2>TDrive is connected to Google Drive.</h2><p>You can close this tab.</p>" if ok else
                        "<h2>Google sign-in did not finish.</h2><p>Go back to TDrive and try again.</p>")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body.encode())
                done.set()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        redirect = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = AUTH_URI + "?" + urllib.parse.urlencode({
                "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
                "scope": SCOPE, "access_type": "offline", "prompt": "consent", "state": state,
                "code_challenge": challenge, "code_challenge_method": "S256"})
            open_url(url)
            deadline = time.monotonic() + timeout
            while not done.wait(0.25):
                if cancel is not None and cancel.is_set():
                    raise GoogleError("Sign-in cancelled. Click Connect Google Drive to try again.")
                if time.monotonic() > deadline:
                    raise GoogleError("Google sign-in timed out. Click Connect Google Drive to try again.")
        finally:
            server.shutdown()
            server.server_close()
        if result.get("state") != state or "code" not in result:
            raise GoogleError(f"Google sign-in failed: {result.get('error', 'no code returned')}")
        r = httpx.post(TOKEN_URI, data={
            "code": result["code"], "client_id": client["client_id"], "client_secret": client["client_secret"],
            "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier}, timeout=30)
        if r.status_code != 200:
            raise GoogleError(f"Google refused the sign-in: {r.text[:200]}")
        token = r.json()
        token["expires_at"] = time.time() + int(token.get("expires_in", 3600)) - 60
        self._token = token
        self._save()

    async def access_token(self, http: httpx.AsyncClient, force: bool = False) -> str:
        async with self._lock:
            if not self.connected:
                raise NotConnected("Connect Google Drive first.")
            if force or time.time() >= self._token.get("expires_at", 0):
                client = self.client()
                r = await http.post(TOKEN_URI, data={
                    "client_id": client["client_id"], "client_secret": client["client_secret"],
                    "refresh_token": self._token["refresh_token"], "grant_type": "refresh_token"})
                if r.status_code != 200:
                    if r.status_code in (400, 401):
                        self.disconnect()
                        raise NotConnected("Google sign-in expired. Connect Google Drive again.")
                    raise GoogleError(f"Could not refresh the Google sign-in ({r.status_code}).")
                fresh = r.json()
                self._token.update(fresh)
                self._token["expires_at"] = time.time() + int(fresh.get("expires_in", 3600)) - 60
                self._save()
            return self._token["access_token"]


@dataclass
class GoogleItem:
    id: str
    name: str
    mime: str
    size: int
    md5: str
    owned: bool
    folder: str

    @property
    def native(self) -> bool:
        return self.mime.startswith(NATIVE_PREFIX)


class GoogleDrive:
    """The small part of the Drive v3 API the move needs."""

    def __init__(self, auth: GoogleAuth, http: Optional[httpx.AsyncClient] = None):
        self.auth = auth
        self.http = http or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=20), follow_redirects=True)
        self.resource_keys: dict[str, str] = {}

    async def close(self) -> None:
        await self.http.aclose()

    def _key_header(self) -> dict:
        if not self.resource_keys:
            return {}
        return {"X-Goog-Drive-Resource-Keys": ",".join(f"{i}/{k}" for i, k in self.resource_keys.items())}

    async def _request(self, method: str, url: str, **kw) -> httpx.Response:
        delay = 1.0
        refreshed = False
        extra = kw.pop("headers", {})
        for attempt in range(8):
            token = await self.auth.access_token(self.http)
            headers = {**extra, **self._key_header(), "Authorization": f"Bearer {token}"}
            try:
                r = await self.http.request(method, url, headers=headers, **kw)
            except httpx.TransportError:
                if attempt == 7:
                    raise
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            if r.status_code == 401 and not refreshed:
                refreshed = True
                await self.auth.access_token(self.http, force=True)
                continue
            if r.status_code == 429 or r.status_code >= 500 or (
                    r.status_code == 403 and "ateLimitExceeded" in r.text):
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            if r.status_code == 404:
                raise GoogleError("Google Drive couldn't find that item, or your Google account has no access to it")
            if r.status_code >= 400:
                raise GoogleError(f"Google Drive error {r.status_code}: {r.text[:200]}")
            return r
        raise GoogleError("Google Drive kept refusing requests. Try again later.")

    async def get(self, file_id: str) -> dict:
        r = await self._request("GET", f"{API}/files/{file_id}", params={
            "fields": "id,name,mimeType,size,md5Checksum,ownedByMe,shortcutDetails", "supportsAllDrives": "true"})
        return r.json()

    async def export(self, file_id: str, mime: str) -> bytes:
        r = await self._request("GET", f"{API}/files/{file_id}/export", params={"mimeType": mime})
        return r.content

    async def about(self) -> dict:
        r = await self._request("GET", f"{API}/about", params={
            "fields": "user(displayName,emailAddress),storageQuota(limit,usage,usageInDrive,usageInDriveTrash)"})
        return r.json()

    async def children(self, folder_id: str) -> list[dict]:
        out, page = [], None
        while True:
            params = {"q": f"'{folder_id}' in parents and trashed = false", "pageSize": 1000,
                      "fields": "nextPageToken,files(id,name,mimeType,size,md5Checksum,ownedByMe,resourceKey)",
                      "orderBy": "folder,name", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if page:
                params["pageToken"] = page
            data = (await self._request("GET", f"{API}/files", params=params)).json()
            for f in data.get("files", []):
                if f.get("resourceKey"):
                    self.resource_keys[f["id"]] = f["resourceKey"]
            out.extend(data.get("files", []))
            page = data.get("nextPageToken")
            if not page:
                return out

    async def walk(self, folder_id: str, path: str, found: Callable[[int], None] = lambda n: None
                   ) -> AsyncIterator[GoogleItem]:
        """Yields every file and folder under folder_id; folder holds the item's parent path relative to the start."""
        pending = [(folder_id, path)]
        count = 0
        while pending:
            fid, fpath = pending.pop(0)
            for f in await self.children(fid):
                item = GoogleItem(f["id"], _safe_name(f["name"]), f["mimeType"], int(f.get("size") or 0),
                                  f.get("md5Checksum", ""), bool(f.get("ownedByMe", True)), fpath)
                count += 1
                found(count)
                yield item
                if item.mime == FOLDER:
                    pending.append((item.id, f"{fpath}/{item.name}" if fpath else item.name))

    async def download(self, file_id: str, piece: int = 1 << 20) -> AsyncIterator[bytes]:
        token = await self.auth.access_token(self.http)
        headers = {"Authorization": f"Bearer {token}"}
        if file_id in self.resource_keys:
            headers["X-Goog-Drive-Resource-Keys"] = f"{file_id}/{self.resource_keys[file_id]}"
        async with self.http.stream("GET", f"{API}/files/{file_id}", params={"alt": "media", "supportsAllDrives": "true"},
                                    headers=headers) as r:
            if r.status_code >= 400:
                await r.aread()
                raise GoogleError(f"Google Drive error {r.status_code}: {r.text[:200]}")
            async for data in r.aiter_bytes(piece):
                yield data

    async def trash(self, file_id: str) -> None:
        await self._request("PATCH", f"{API}/files/{file_id}", json={"trashed": True})


_PUBLIC_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TDrive"}
_DOC_KINDS = {"document": "application/vnd.google-apps.document",
              "spreadsheets": "application/vnd.google-apps.spreadsheet",
              "presentation": "application/vnd.google-apps.presentation",
              "drawings": "application/vnd.google-apps.drawing"}
_EXPORT_URLS = {"application/vnd.google-apps.document": "https://docs.google.com/document/d/{id}/export?format=docx",
                "application/vnd.google-apps.spreadsheet": "https://docs.google.com/spreadsheets/d/{id}/export?format=xlsx",
                "application/vnd.google-apps.presentation":
                    "https://docs.google.com/presentation/d/{id}/export/pptx",
                "application/vnd.google-apps.drawing": "https://docs.google.com/drawings/d/{id}/export/pdf"}


class PublicDrive(GoogleDrive):
    """Reads folders and files shared with "Anyone with the link", without a Google account.

    Sizes are not listed for public folders, so items start with size -1 and learn it when downloaded."""

    def __init__(self, http: Optional[httpx.AsyncClient] = None):
        super().__init__(None, http or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=20), follow_redirects=True,
                                                          headers=_PUBLIC_UA))
        self.sizes: dict[str, int] = {}
        self.names: dict[str, str] = {}

    async def _get(self, url: str, **kw) -> httpx.Response:
        delay = 1.0
        for attempt in range(6):
            try:
                r = await self.http.get(url, **kw)
            except httpx.TransportError:
                if attempt == 5:
                    raise
                await asyncio.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 429 or r.status_code >= 500:
                await asyncio.sleep(delay)
                delay *= 2
                continue
            if r.status_code in (401, 403, 404):
                raise GoogleError("Google Drive says this link is private or gone. Ask the owner to share it with "
                                  "\"Anyone with the link\".")
            r.raise_for_status()
            return r
        raise GoogleError("Google Drive kept refusing requests. Try again later.")

    @staticmethod
    def _parse_listing(text: str) -> tuple[str, list[dict]]:
        import html
        import re

        title = re.search(r"<title>(.*?)</title>", text, re.S)
        out = []
        for m in re.finditer(r'<div class="flip-entry" id="entry-([^"]+)"(.*?)<div class="flip-entry-title">(.*?)</div>',
                             text, re.S):
            fid, body, name = m.group(1), m.group(2), html.unescape(m.group(3)).strip()
            mime_m = re.search(r"/type/([^\"'?]+)", body)
            mime = urllib.parse.unquote(mime_m.group(1)) if mime_m else "application/octet-stream"
            href = re.search(r'<a href="([^"]+)"', body)
            href = html.unescape(href.group(1)) if href else ""
            if "/folders/" in href:
                mime = FOLDER
            kind = re.search(r"docs\.google\.com/(document|spreadsheets|presentation|drawings)/d/", href)
            if kind:
                mime = _DOC_KINDS[kind.group(1)]
            out.append({"id": fid, "name": name, "mimeType": mime, "size": "-1", "ownedByMe": False})
        return (html.unescape(title.group(1)).strip() if title else ""), out

    async def children(self, folder_id: str) -> list[dict]:
        r = await self._get("https://drive.google.com/embeddedfolderview", params={"id": folder_id})
        title, items = self._parse_listing(r.text)
        if title:
            self.names[folder_id] = title
        for f in items:
            self.names[f["id"]] = f["name"]
        return items

    async def get(self, file_id: str) -> dict:
        async with self.http.stream("GET", "https://drive.usercontent.google.com/download",
                                    params={"id": file_id, "export": "download", "confirm": "t"}) as resp:
            is_file = resp.status_code < 400 and "text/html" not in resp.headers.get("content-type", "")
            disp = resp.headers.get("content-disposition", "")
            size = int(resp.headers.get("content-length") or -1)
        if not is_file:
            r = await self._get("https://drive.google.com/embeddedfolderview", params={"id": file_id})
            title, _ = self._parse_listing(r.text)
            if 'class="flip-entries"' not in r.text or not title:
                raise GoogleError("Google Drive says this link is private or gone. Ask the owner to share it with "
                                  "\"Anyone with the link\".")
            return {"id": file_id, "name": title, "mimeType": FOLDER, "ownedByMe": False}
        name = _disposition_name(disp) or self.names.get(file_id) or "Download"
        self.sizes[file_id] = size
        return {"id": file_id, "name": name, "mimeType": _guess_mime(name), "size": str(size), "ownedByMe": False}

    async def doc_meta(self, file_id: str, mime: str, kind: str) -> dict:
        import html
        import re

        r = await self._get(f"https://docs.google.com/{kind}/d/{file_id}/edit")
        title = re.search(r"<title>(.*?)</title>", r.text, re.S)
        name = html.unescape(title.group(1)).rsplit(" - Google ", 1)[0].strip() if title else ""
        return {"id": file_id, "name": name or "Google file", "mimeType": mime, "ownedByMe": False}

    async def export(self, file_id: str, mime: str) -> bytes:
        native = next(k for k, v in EXPORTS.items() if v[0] == mime)
        r = await self._get(_EXPORT_URLS[native].format(id=file_id))
        if "text/html" in r.headers.get("content-type", ""):
            raise GoogleError("Google wouldn't export this file. It may be private.")
        return r.content

    async def download(self, file_id: str, piece: int = 1 << 20) -> AsyncIterator[bytes]:
        params = {"id": file_id, "export": "download", "confirm": "t"}
        async with self.http.stream("GET", "https://drive.usercontent.google.com/download", params=params) as r:
            if r.status_code >= 400 or "text/html" in r.headers.get("content-type", ""):
                await r.aread()
                raise GoogleError(f"Google Drive refused the download ({r.status_code}). The file may be private or "
                                  "over its download limit for today.")
            if r.headers.get("content-length"):
                self.sizes[file_id] = int(r.headers["content-length"])
            async for data in r.aiter_bytes(piece):
                yield data

    async def trash(self, file_id: str) -> None:
        raise GoogleError("Public links are only copied, never removed")


def _disposition_name(disp: str) -> str:
    import re

    m = re.search(r"filename\*=UTF-8''([^;]+)", disp)
    if m:
        return urllib.parse.unquote(m.group(1))
    m = re.search(r'filename="([^"]+)"', disp)
    return m.group(1) if m else ""


def _guess_mime(name: str) -> str:
    import mimetypes

    return mimetypes.guess_type(name)[0] or "application/octet-stream"


@dataclass
class MoveProgress:
    phase: str = "scanning"
    found: int = 0
    files_total: int = 0
    files_done: int = 0
    bytes_total: int = 0
    bytes_done: int = 0
    current_bytes: int = 0
    freed: int = 0
    skipped_native: int = 0
    skipped_shared: int = 0
    current: str = ""
    failed: list = field(default_factory=list)
    error: str = ""
    existing: int = 0
    existing_names: list = field(default_factory=list)
    skipped_existing: int = 0

    def snapshot(self) -> dict:
        return dict(self.__dict__, failed=list(self.failed))


class GoogleMove:
    """Copies a selection of Google Drive folders into TDrive, then trashes the copied originals.

    With ask, a run that finds files already in TDrive pauses in the "asking" phase until answer() says whether to
    replace them, keep both or skip them. A replaced file goes to the TDrive trash once its new version is stored."""

    def __init__(self, engine, drive: GoogleDrive, sources: list[tuple], remove: bool,
                 on_progress: Callable[[dict], None] = lambda p: None, files: Optional[list] = None,
                 export_native: bool = False, ask: bool = False):
        self.ask = ask
        self.choice: Optional[str] = None
        self.existing: dict[str, int] = {}
        self.engine = engine
        self.drive = drive
        self.sources = sources
        self.files = list(files or [])
        self.export_native = export_native
        self.remove = remove
        self.on_progress = on_progress
        self.state_path = engine.base / "google_moved.json"
        self.state: dict = json.loads(self.state_path.read_text("utf-8")) if self.state_path.exists() else {}
        self.progress = MoveProgress()
        self.dest = getattr(drive, "dest", DEST_ROOT)
        self.cancelled = False
        self._last_emit = 0.0

    def cancel(self) -> None:
        self.cancelled = True

    def answer(self, choice: str) -> None:
        if choice not in ("replace", "keep", "skip"):
            raise ValueError("Choose replace, keep or skip")
        self.choice = choice

    @staticmethod
    def _filename(item: GoogleItem) -> str:
        export = EXPORTS.get(item.mime) if item.native else None
        return item.name + (export[1] if export and not item.name.lower().endswith(export[1]) else "")

    def _find_existing(self, files: list[GoogleItem]) -> dict[str, int]:
        """Item id to the TDrive file it would replace: its own earlier copy, or one with the same name and place."""
        out: dict[str, int] = {}
        taken = set()
        for item in files:
            entry = self.state.get(item.id)
            if self._stored(entry):
                if self.remove:
                    continue
                found = entry["tdrive_id"]
            else:
                folder = f"/{self.dest}/{item.folder}" if item.folder else f"/{self.dest}"
                rec = self.engine.db.resolve_path(f"{folder}/{self._filename(item)}")
                if rec is None or rec.is_dir:
                    continue
                found = rec.id
            if found not in taken:
                taken.add(found)
                out[item.id] = found
        return out

    async def _settle_existing(self, files: list[GoogleItem]) -> list[GoogleItem]:
        p = self.progress
        self.existing = await asyncio.to_thread(self._find_existing, files)
        if not self.existing:
            return files
        p.existing = len(self.existing)
        p.existing_names = [f"{f.folder}/{f.name}" if f.folder else f.name for f in files if f.id in self.existing][:5]
        p.phase = "asking"
        self._emit(True)
        while self.choice is None and not self.cancelled:
            await asyncio.sleep(0.1)
        if self.choice != "skip":
            return files
        p.skipped_existing = len(self.existing)
        return [f for f in files if f.id not in self.existing]

    def _put_in_place(self, old_id: int, rec) -> None:
        db = self.engine.db
        old = db.get(old_id)
        if old is None or old.trashed_at is not None or old.id == rec.id:
            return
        with db.tx():
            db.trash(old.id)
            db.move(rec.id, old.parent_id, old.name)

    def _emit(self, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last_emit > 0.3:
            self._last_emit = now
            try:
                self.on_progress(self.progress.snapshot())
            except Exception:
                pass

    def _save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state), "utf-8")
        tmp.replace(self.state_path)

    async def scan(self) -> list[GoogleItem]:
        items: list[GoogleItem] = []

        def found(n: int) -> None:
            self.progress.found += 1
            self._emit()

        items.extend(self.files)
        for source in self.sources:
            source_id, source_name = source[0], _safe_name(source[1])
            parent = source[2] if len(source) > 2 else ""
            if source_id != "root":
                items.append(GoogleItem(source_id, source_name, FOLDER, 0, "", True, parent))
                start = f"{parent}/{source_name}" if parent else source_name
            else:
                start = ""
            async for item in self.drive.walk(source_id, start, found):
                if self.cancelled:
                    break
                items.append(item)
        return items

    async def run(self) -> dict:
        p = self.progress
        try:
            items = await self.scan()
            files = []
            for item in items:
                if item.mime == FOLDER:
                    await asyncio.to_thread(self.engine.db.mkdirs, f"/{self.dest}/{item.folder}/{item.name}")
                elif item.native and not (self.export_native and item.mime in EXPORTS):
                    p.skipped_native += 1
                elif self._finished(item) and not (self.ask and self._stored(self.state.get(item.id))):
                    continue
                else:
                    files.append(item)
            if self.ask:
                files = await self._settle_existing(files)
            p.files_total = len(files)
            p.bytes_total = sum(max(0, f.size) for f in files)
            p.phase = "moving"
            self._emit(True)
            for item in files:
                if self.cancelled:
                    break
                p.current = f"{item.folder}/{item.name}" if item.folder else item.name
                self._emit(True)
                try:
                    await self._move_one(item)
                except asyncio.CancelledError:
                    if self.cancelled:
                        break
                    raise
                except Exception as e:
                    log.warning("Google move failed for %s: %s", item.name, e)
                    p.failed.append({"name": p.current, "error": str(e) or e.__class__.__name__})
                p.files_done += 1
                p.bytes_done += max(0, item.size)
                self._emit(True)
            p.phase = "cancelled" if self.cancelled else "done"
        except Exception as e:
            p.phase = "failed"
            p.error = str(e) or e.__class__.__name__
        p.current = ""
        self._emit(True)
        return p.snapshot()

    def _stored(self, entry: Optional[dict]) -> bool:
        """The earlier copy still exists in TDrive and is not in its trash."""
        rec = self.engine.db.get(entry["tdrive_id"]) if entry else None
        return rec is not None and rec.trashed_at is None

    def _finished(self, item: GoogleItem) -> bool:
        entry = self.state.get(item.id)
        if entry and entry["trashed"]:
            if not getattr(self.drive, "local", False):
                return True
            entry["trashed"] = False
        return not self.remove and self._stored(entry)

    async def _move_one(self, item: GoogleItem) -> None:
        entry = self.state.get(item.id)
        old_id = self.existing.get(item.id)
        if old_id is not None or not self._stored(entry):
            rec = await self._copy(item)
            if old_id is not None and self.choice == "replace":
                await asyncio.to_thread(self._put_in_place, old_id, rec)
            entry = {"tdrive_id": rec.id, "trashed": False, "size": rec.size}
            self.state[item.id] = entry
            self._save()
        if self.remove and item.owned and not item.native and not entry["trashed"]:
            await self.drive.trash(item.id)
            entry["trashed"] = True
            self._save()
            self.progress.freed += item.size
        elif self.remove and not item.owned:
            self.progress.skipped_shared += 1

    async def _copy(self, item: GoogleItem):
        engine = self.engine
        chunk_size = engine.chunk_size
        md5 = hashlib.md5()
        received = 0
        export = EXPORTS.get(item.mime) if item.native else None
        filename = self._filename(item)

        async def blocks() -> AsyncIterator[bytes]:
            nonlocal received
            if export:
                data = await self.drive.export(item.id, export[0])
                received = len(data)
                for i in range(0, len(data), chunk_size):
                    yield data[i:i + chunk_size]
                return
            buf = bytearray()
            async for data in self.drive.download(item.id):
                if self.cancelled:
                    raise asyncio.CancelledError()
                sent = getattr(self.drive, "sizes", {}).get(item.id, -1)
                if sent >= 0 and sent != item.size:
                    self.progress.bytes_total += sent - max(0, item.size)
                    item.size = sent
                md5.update(data)
                received += len(data)
                buf += data
                while len(buf) >= chunk_size:
                    yield bytes(buf[:chunk_size])
                    del buf[:chunk_size]
            if item.size >= 0 and received != item.size:
                raise GoogleError(f"Got {received} of {item.size} bytes from {self.dest}")
            if item.md5 and md5.hexdigest() != item.md5:
                raise GoogleError("The copy from Google did not match Google's checksum")
            if buf:
                yield bytes(buf)

        parent = await asyncio.to_thread(engine.db.mkdirs, f"/{self.dest}/{item.folder}")
        name = engine.db.unique_name(parent, filename)
        job = engine.new_job("upload", name, max(0, item.size))

        async def tick() -> None:
            while True:
                if item.size >= 0 and job.total != item.size:
                    job.total = item.size
                self.progress.current_bytes = min(max(0, item.size), (received + job.done) // 2)
                self._emit()
                await asyncio.sleep(0.4)

        ticker = asyncio.ensure_future(tick())
        try:
            mime = export[0] if export else (None if item.mime == "application/octet-stream" else item.mime)
            rec = await engine.store_stream(parent, name, blocks(), job, replace=False, mime=mime)
        finally:
            ticker.cancel()
            self.progress.current_bytes = 0
        stored = sum(c.size for c in engine.db.chunks(rec.id))
        if export:
            if stored != rec.size or rec.size != received:
                raise GoogleError("TDrive did not store the whole file")
        elif rec.size != received or stored != received or (item.size >= 0 and rec.size != item.size):
            raise GoogleError(f"TDrive did not store the whole file, so it was left in {self.dest}")
        return rec


def importable(meta: dict) -> bool:
    """Folders, ordinary files and the Google files that export to Office formats."""
    mime = meta.get("mimeType", "")
    return mime == FOLDER or not mime.startswith(NATIVE_PREFIX) or mime in EXPORTS


def picked(nodes: list[dict], parent: str = "") -> tuple[list[tuple[str, str, str]], list[GoogleItem]]:
    """Turns a ticked tree into GoogleMove sources and files.

    Each node is {"meta": Drive file dict, "state": "all" | "some" | "none", "children": [nodes]}. A folder ticked
    as a whole is copied with everything in it; a partly ticked folder only contributes what is ticked inside."""
    sources: list[tuple[str, str, str]] = []
    files: list[GoogleItem] = []
    for node in nodes:
        meta, state = node["meta"], node["state"]
        name = _safe_name(meta.get("name", ""))
        if state == "all":
            if meta.get("mimeType") == FOLDER:
                sources.append((meta["id"], name, parent))
            else:
                files.append(GoogleItem(meta["id"], name, meta.get("mimeType", ""), int(meta.get("size") or 0),
                                        meta.get("md5Checksum", ""), bool(meta.get("ownedByMe", False)), parent))
        elif state == "some":
            s, f = picked(node.get("children") or [], f"{parent}/{name}" if parent else name)
            sources += s
            files += f
    return sources, files


async def resolve_link(drive: GoogleDrive, url: str) -> tuple[list[tuple[str, str]], list[GoogleItem], str, dict]:
    """Turns a share link into GoogleMove sources: a folder to walk, or a single file.

    Returns (sources, files, name, the link target's Drive metadata)."""
    file_id, key = parse_link(url)
    if key:
        drive.resource_keys[file_id] = key
    doc = re.search(r"docs\.google\.com/(document|spreadsheets|presentation|drawings)/", url or "")
    if doc and isinstance(drive, PublicDrive):
        meta = await drive.doc_meta(file_id, _DOC_KINDS[doc.group(1)], doc.group(1))
    else:
        meta = await drive.get(file_id)
    if meta.get("mimeType") == "application/vnd.google-apps.shortcut":
        target = (meta.get("shortcutDetails") or {}).get("targetId")
        if not target:
            raise GoogleError("That link points to a shortcut whose target is gone")
        meta = await drive.get(target)
    name = _safe_name(meta.get("name", ""))
    if meta.get("mimeType") == FOLDER:
        return [(meta["id"], name)], [], name, meta
    item = GoogleItem(meta["id"], name, meta.get("mimeType", ""), int(meta.get("size") or 0),
                      meta.get("md5Checksum", ""), bool(meta.get("ownedByMe", False)), "")
    if item.native and item.mime not in EXPORTS:
        raise GoogleError("This kind of Google file (for example a Form or Site) can't be copied")
    return [], [item], name, meta
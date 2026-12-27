import contextlib
import logging
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import formatdate
from typing import Optional
from urllib.parse import quote, unquote, urlparse
from xml.sax.saxutils import escape

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import Response, StreamingResponse

from .chunker import rechunk
from .httprange import parse_range
from .db import ROOT_ID, FileRecord, NameConflict
from .engine import Engine

log = logging.getLogger("tdrive.webdav")

DAV_METHODS = ["GET", "HEAD", "PUT", "DELETE", "OPTIONS", "PROPFIND", "PROPPATCH", "MKCOL", "MOVE", "COPY",
               "LOCK", "UNLOCK"]
_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}
_QUOTA_BYTES = 1 << 50


class HostGuard:
    """Rejects requests whose Host header is not loopback, which blocks DNS rebinding from web pages."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            host = ""
            for k, v in scope.get("headers", []):
                if k == b"host":
                    host = v.decode("latin-1")
                    break
            hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host[1:host.find("]")]
            if hostname.lower() not in _ALLOWED_HOSTS:
                await Response(status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def _http_date(ts: float) -> str:
    return formatdate(ts, usegmt=True)


def _iso_date(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _etag(rec: FileRecord) -> str:
    return f'"{rec.sha256[:32]}"' if rec.sha256 else f'"{rec.id}-{int(rec.modified_at)}"'


def _norm(path: str) -> str:
    return "/" + "/".join(p for p in path.split("/") if p)


def _split(path: str) -> tuple[str, str]:
    path = _norm(path)
    parent, _, name = path.rpartition("/")
    return parent or "/", name


def create_app(engine: Engine) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(HostGuard)

    def db():
        return engine.db

    def href(rec: FileRecord) -> str:
        path = db().path_of(rec.id)
        if rec.is_dir and not path.endswith("/"):
            path += "/"
        return quote(path)

    def prop_xml(rec: FileRecord) -> str:
        name = escape(rec.name or "TDrive")
        parts = [f"<D:displayname>{name}</D:displayname>",
                 f"<D:getlastmodified>{_http_date(rec.modified_at)}</D:getlastmodified>",
                 f"<D:creationdate>{_iso_date(rec.created_at)}</D:creationdate>",
                 "<D:supportedlock><D:lockentry><D:lockscope><D:exclusive/></D:lockscope>"
                 "<D:locktype><D:write/></D:locktype></D:lockentry></D:supportedlock>"]
        if rec.is_dir:
            used, _ = db().usage()
            parts += ["<D:resourcetype><D:collection/></D:resourcetype>",
                      f"<D:quota-used-bytes>{used}</D:quota-used-bytes>",
                      f"<D:quota-available-bytes>{_QUOTA_BYTES - used}</D:quota-available-bytes>"]
        else:
            parts += ["<D:resourcetype/>",
                      f"<D:getcontentlength>{rec.size}</D:getcontentlength>",
                      f"<D:getcontenttype>{escape(rec.mime or 'application/octet-stream')}</D:getcontenttype>",
                      f"<D:getetag>{escape(_etag(rec))}</D:getetag>"]
        return (f"<D:response><D:href>{href(rec)}</D:href><D:propstat><D:prop>{''.join(parts)}</D:prop>"
                "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")

    def multistatus(body: str) -> Response:
        xml = f'<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">{body}</D:multistatus>'
        return Response(xml, status_code=207, media_type='application/xml; charset="utf-8"')

    async def propfind(request: Request, path: str) -> Response:
        rec = db().resolve_path(path)
        if rec is None:
            return Response(status_code=404)
        items = [rec]
        if rec.is_dir and request.headers.get("depth", "1") != "0":
            items += db().children(rec.id)
        return multistatus("".join(prop_xml(r) for r in items))

    async def proppatch(request: Request, path: str) -> Response:
        rec = db().resolve_path(path)
        if rec is None:
            return Response(status_code=404)
        body = await request.body()
        names = []
        try:
            root = ET.fromstring(body) if body else None
            if root is not None:
                for prop in root.iter("{DAV:}prop"):
                    names += [child.tag for child in prop]
        except ET.ParseError:
            return Response(status_code=400)
        props = ""
        for i, tag in enumerate(names):
            ns, _, local = tag[1:].partition("}") if tag.startswith("{") else ("", "", tag)
            props += f'<P{i}:{local} xmlns:P{i}="{escape(ns)}"/>' if ns else f"<{local}/>"
        return multistatus(f"<D:response><D:href>{href(rec)}</D:href><D:propstat><D:prop>{props}</D:prop>"
                           "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")

    async def get(request: Request, path: str) -> Response:
        rec = db().resolve_path(path)
        if rec is None:
            return Response(status_code=404)
        if rec.is_dir:
            rows = "".join(f'<li><a href="{href(c)}">{escape(c.name)}{"/" if c.is_dir else ""}</a></li>'
                           for c in db().children(rec.id))
            return Response(f"<html><body><h3>{escape(db().path_of(rec.id))}</h3><ul>{rows}</ul></body></html>",
                            media_type="text/html")
        headers = {"Accept-Ranges": "bytes", "ETag": _etag(rec), "Last-Modified": _http_date(rec.modified_at)}
        media = rec.mime or "application/octet-stream"
        try:
            rng = parse_range(request.headers.get("range"), rec.size)
        except ValueError:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{rec.size}"})
        if_range = request.headers.get("if-range")
        if rng and if_range and if_range != headers["ETag"]:
            rng = None
        if rec.size == 0:
            return Response(b"", media_type=media, headers=headers)
        if rng:
            start, end = rng
            status = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{rec.size}"
        else:
            start, end, status = 0, rec.size - 1, 200
        headers["Content-Length"] = str(end - start + 1)
        if request.method == "HEAD":
            return Response(status_code=status, headers=headers, media_type=media)
        if start == 0:
            db().touch(rec.id)
        reader = engine.stream_range if rng else engine.iter_range
        return StreamingResponse(reader(rec, start, end), status_code=status, headers=headers, media_type=media)

    async def put(request: Request, path: str) -> Response:
        parent_path, name = _split(path)
        parent = db().resolve_path(parent_path)
        if parent is None or not parent.is_dir:
            return Response(status_code=409)
        existing = db().child_by_name(parent.id, name)
        if existing is not None and existing.is_dir:
            return Response(status_code=405)
        total = int(request.headers.get("content-length") or 0)
        job = engine.new_job("upload", name, total, source="WebDAV")
        try:
            await engine.store_stream(parent.id, name, rechunk(request.stream(), engine.chunk_size), job,
                                      replace=True)
        except Exception as e:
            log.warning("PUT %s failed: %s", path, e)
            return Response(status_code=500)
        return Response(status_code=204 if existing else 201)

    async def mkcol(request: Request, path: str) -> Response:
        parent_path, name = _split(path)
        if not name:
            return Response(status_code=405)
        parent = db().resolve_path(parent_path)
        if parent is None or not parent.is_dir:
            return Response(status_code=409)
        try:
            db().mkdir(parent.id, name)
        except NameConflict:
            return Response(status_code=405)
        except ValueError:
            return Response(status_code=400)
        return Response(status_code=201)

    async def delete(request: Request, path: str) -> Response:
        rec = db().resolve_path(path)
        if rec is None:
            return Response(status_code=404)
        if rec.id == ROOT_ID:
            return Response(status_code=403)
        db().trash(rec.id)
        return Response(status_code=204)

    async def move_or_copy(request: Request, path: str) -> Response:
        rec = db().resolve_path(path)
        if rec is None:
            return Response(status_code=404)
        if rec.id == ROOT_ID:
            return Response(status_code=403)
        dest_header = request.headers.get("destination")
        if not dest_header:
            return Response(status_code=400)
        dest_parent_path, dest_name = _split(unquote(urlparse(dest_header).path))
        dest_parent = db().resolve_path(dest_parent_path)
        if dest_parent is None or not dest_parent.is_dir or not dest_name:
            return Response(status_code=409)
        overwrite = request.headers.get("overwrite", "T").upper() != "F"
        existing = db().child_by_name(dest_parent.id, dest_name)
        if existing is not None and existing.id == rec.id:
            return Response(status_code=204 if request.method == "MOVE" else 403)
        if existing is not None:
            if not overwrite:
                return Response(status_code=412)
            db().trash(existing.id)
        try:
            if request.method == "MOVE":
                db().move(rec.id, dest_parent.id, dest_name)
            else:
                db().copy(rec.id, dest_parent.id, dest_name)
        except (ValueError, NameConflict):
            return Response(status_code=409)
        return Response(status_code=204 if existing else 201)

    async def lock(request: Request, path: str) -> Response:
        token = f"opaquelocktoken:{uuid.uuid4()}"
        timeout = request.headers.get("timeout", "Second-3600")
        body = (f'<?xml version="1.0" encoding="utf-8"?><D:prop xmlns:D="DAV:"><D:lockdiscovery><D:activelock>'
                "<D:locktype><D:write/></D:locktype><D:lockscope><D:exclusive/></D:lockscope>"
                f"<D:depth>infinity</D:depth><D:timeout>{escape(timeout)}</D:timeout>"
                f"<D:locktoken><D:href>{token}</D:href></D:locktoken>"
                f"<D:lockroot><D:href>{quote(_norm(path))}</D:href></D:lockroot>"
                "</D:activelock></D:lockdiscovery></D:prop>")
        return Response(body, status_code=200, media_type='application/xml; charset="utf-8"',
                        headers={"Lock-Token": f"<{token}>"})

    async def unlock(request: Request, path: str) -> Response:
        return Response(status_code=204)

    async def options(request: Request, path: str) -> Response:
        return Response(status_code=200, headers={"DAV": "1, 2", "MS-Author-Via": "DAV",
                                                  "Allow": ", ".join(DAV_METHODS), "Content-Length": "0"})

    handlers = {"GET": get, "HEAD": get, "PUT": put, "DELETE": delete, "OPTIONS": options,
                "PROPFIND": propfind, "PROPPATCH": proppatch, "MKCOL": mkcol, "MOVE": move_or_copy,
                "COPY": move_or_copy, "LOCK": lock, "UNLOCK": unlock}

    @app.api_route("/{path:path}", methods=DAV_METHODS)
    async def dispatch(request: Request, path: str):
        if request.method == "OPTIONS":
            return await options(request, path)
        if engine.db is None or engine.cipher is None:
            return Response("TDrive is locked", status_code=503)
        return await handlers[request.method](request, _norm(path))

    return app


class _Server(uvicorn.Server):
    def install_signal_handlers(self) -> None:
        pass

    @contextlib.contextmanager
    def capture_signals(self):
        yield


class WebDAVServer:
    """Runs uvicorn on its own thread and event loop so it never blocks the UI or the Telegram engine."""

    def __init__(self, engine: Engine, host: str = "127.0.0.1", port: int = 8080):
        self.engine = engine
        self.host = host
        self.port = port
        self._server: Optional[_Server] = None
        self._thread: Optional[threading.Thread] = None
        self.error = ""

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def running(self) -> bool:
        return bool(self._server and self._server.started and self._thread and self._thread.is_alive())

    def start(self, wait: float = 5.0) -> bool:
        config = uvicorn.Config(create_app(self.engine), host=self.host, port=self.port, log_level="warning",
                                lifespan="off", loop="asyncio", http="h11", timeout_keep_alive=30,
                                access_log=False)
        self._server = _Server(config)
        self.error = ""

        def run():
            try:
                self._server.run()
            except BaseException as e:
                self.error = str(e)
            if not self._server.started and not self.error:
                self.error = f"Could not bind {self.host}:{self.port}"

        self._thread = threading.Thread(target=run, name="tdrive-webdav", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline and not self._server.started and self._thread.is_alive():
            time.sleep(0.05)
        return self.running

    def stop(self) -> None:
        if self._server:
            self._server.should_exit = True
        if self._thread:
            self._thread.join(timeout=5)
        self._server = None
        self._thread = None

    def restart(self, host: str, port: int) -> bool:
        self.stop()
        self.host, self.port = host, port
        return self.start()

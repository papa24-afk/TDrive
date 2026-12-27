"""Connection to the user's own share relay: a small Cloudflare Worker, see the relay folder."""

import base64
import http.client
import json
import logging
import os
import socket
import ssl
import struct
import threading
from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote, unquote, urlsplit

log = logging.getLogger("tdrive.relay")

NEED_RELAY = "Sharing needs your own free Cloudflare relay. Set it up once, then enter its address and key in TDrive."
BLOCKED = ("Your share relay could not be reached. Check the relay address and key in the sharing settings, and your "
           "internet connection.")
_LOCAL = ("127.0.0.1", "localhost")


@dataclass(frozen=True)
class Relay:
    host: str
    port: int = 443
    key: str = ""
    tls: bool = True
    proxy: Optional[tuple[str, int, str, str]] = None

    @property
    def netloc(self) -> str:
        return self.host if self.port == (443 if self.tls else 80) else f"{self.host}:{self.port}"

    @property
    def url(self) -> str:
        return f"{'https' if self.tls else 'http'}://{self.netloc}"

    @property
    def headers(self) -> str:
        return f"Host: {self.netloc}\r\n" + (f"X-Relay-Key: {self.key}\r\n" if self.key else "")

    def dial(self, timeout: float = 12) -> socket.socket:
        failed = ""
        if self.proxy is not None:
            try:
                return self._secure(self._through_proxy(min(timeout, 5)))
            except Exception as e:
                failed = f"proxy: {e}; direct: "
                log.info("Proxy failed (%s), connecting to the relay directly", e)
        try:
            return self._secure(_connect(self.host, self.port, timeout, 3))
        except Exception as e:
            raise OSError(f"Relay unreachable ({failed}{e})") from e

    def _secure(self, sock: socket.socket) -> socket.socket:
        try:
            if self.tls:
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
            sock.settimeout(60)
            return sock
        except Exception:
            sock.close()
            raise

    def _through_proxy(self, timeout: float) -> socket.socket:
        host, port, user, password = self.proxy
        sock = _connect(host, port, timeout, 2)
        try:
            sock.settimeout(timeout)
            auth = ""
            if user:
                auth = "Proxy-Authorization: Basic " + base64.b64encode(f"{user}:{password}".encode()).decode() + "\r\n"
            target = f"{self.host}:{self.port}"
            sock.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n{auth}\r\n".encode())
            buf = b""
            while b"\r\n\r\n" not in buf:
                piece = sock.recv(1)
                if not piece or len(buf) > 16384:
                    raise OSError("no answer from the proxy")
                buf += piece
            status = buf.split(b"\r\n", 1)[0].decode("latin-1").split()
            if len(status) < 2 or status[1] != "200":
                raise OSError("the proxy refused: " + " ".join(status[1:]))
            return sock
        except Exception:
            sock.close()
            raise

    def check(self) -> None:
        """Raises OSError with a readable reason when the address or key does not work."""
        try:
            code, body = relay_request(self, "GET", "/_health", timeout=15)
        except Exception as e:
            raise OSError(f"Could not reach {self.host}. Check the address and your internet connection.") from e
        if code == 401:
            raise OSError("The relay answered, but the key is wrong. Use the RELAY_KEY you set on Cloudflare.")
        if code == 503:
            raise OSError("The relay is running but has no RELAY_KEY yet. Add it on Cloudflare first.")
        if code != 200 or b"tdrive-relay" not in body:
            raise OSError("That address answered, but it is not a TDrive relay.")


def parse_relay(address: str, key: str = "", proxy: str = "") -> Optional[Relay]:
    """Reads what the user typed. An empty address means sharing is not set up."""
    address, key, proxy = address.strip(), key.strip(), proxy.strip()
    if not address:
        return None
    parts = urlsplit(address if "://" in address else f"https://{address}")
    try:
        port = parts.port
    except ValueError:
        port = -1
    if not parts.hostname or port == -1 or not address.isascii() or any(c.isspace() for c in address):
        raise ValueError("Enter the relay address, for example https://tdrive-relay.yourname.workers.dev")
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in _LOCAL):
        raise ValueError("The relay address must start with https://")
    if not key.isascii() or not key.isprintable():
        raise ValueError("The relay key can only contain plain letters, numbers and symbols")
    tls = parts.scheme == "https"
    return Relay(parts.hostname, port or (443 if tls else 80), key, tls, _parse_proxy(proxy))


def _parse_proxy(proxy: str) -> Optional[tuple[str, int, str, str]]:
    if not proxy:
        return None
    parts = urlsplit(proxy if "://" in proxy else f"http://{proxy}")
    try:
        if parts.scheme == "http" and parts.hostname and parts.port:
            return parts.hostname, parts.port, unquote(parts.username or ""), unquote(parts.password or "")
    except ValueError:
        pass
    raise ValueError("Enter the proxy as http://name:password@host:port")


def _addresses(host: str, port: int) -> list[str]:
    try:
        found = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        return list(dict.fromkeys(a[4][0] for a in found))
    except OSError:
        pass
    try:
        from java.net import InetAddress  # type: ignore
        ips = [str(a.getHostAddress()) for a in InetAddress.getAllByName(host)]
        return [ip for ip in ips if ":" not in ip]
    except Exception:
        pass
    try:
        import urllib.request
        with urllib.request.urlopen(f"https://8.8.8.8/resolve?name={quote(host)}&type=A", timeout=5) as resp:
            answers = json.loads(resp.read()).get("Answer", [])
        return [a["data"] for a in answers if a.get("type") == 1]
    except Exception:
        return []


def _connect(host: str, port: int, timeout: float, tries: int) -> socket.socket:
    last: Exception = OSError(f"{host} was not found")
    for ip in _addresses(host, port)[:tries]:
        try:
            return socket.create_connection((ip, port), timeout=timeout)
        except OSError as e:
            last = e
    raise last


class RelaySession:
    """Keep-alive HTTPS session so multi-chunk uploads reuse one connection."""

    def __init__(self, relay: Relay, timeout: float = 30):
        self.relay = relay
        self.timeout = timeout
        self._tls: Optional[socket.socket] = None
        self._buf = bytearray()

    def _ensure(self) -> socket.socket:
        if self._tls is None:
            self._tls = self.relay.dial(self.timeout)
            self._tls.settimeout(self.timeout)
            self._buf.clear()
        return self._tls

    def _read_exact(self, tls: socket.socket, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = tls.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise EOFError("Connection closed")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _read_line(self, tls: socket.socket) -> bytes:
        line = b""
        while not line.endswith(b"\r\n"):
            line += self._read_exact(tls, 1)
        return line[:-2]

    def _read_response(self, tls: socket.socket) -> tuple[int, bytes]:
        while b"\r\n\r\n" not in self._buf:
            chunk = tls.recv(4096)
            if not chunk:
                raise EOFError("Connection closed before headers")
            self._buf.extend(chunk)
        idx = self._buf.index(b"\r\n\r\n")
        head = bytes(self._buf[:idx])
        del self._buf[:idx + 4]
        lines = head.split(b"\r\n")
        parts = lines[0].decode("latin-1", "replace").split()
        code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 500
        clen = None
        chunked = False
        close_after = False
        for ln in lines[1:]:
            k, _, v = ln.decode("latin-1", "replace").partition(":")
            lk = k.strip().lower()
            lv = v.strip().lower()
            if lk == "content-length" and lv.isdigit():
                clen = int(lv)
            elif lk == "transfer-encoding" and "chunked" in lv:
                chunked = True
            elif lk == "connection" and lv == "close":
                close_after = True
        if chunked:
            body = b""
            while size := int(self._read_line(tls).split(b";")[0], 16):
                body += self._read_exact(tls, size)
                self._read_line(tls)
            self._read_line(tls)
        else:
            body = self._read_exact(tls, clen) if clen is not None else b""
        if close_after:
            self.close()
        return code, body

    def request(self, method: str, path: str, body: bytes = b"",
                content_type: str = "application/octet-stream") -> tuple[int, bytes]:
        req = (
            f"{method} {path} HTTP/1.1\r\n"
            f"{self.relay.headers}"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Connection: keep-alive\r\n\r\n"
        ).encode("ascii")
        for attempt in range(2):
            tls = self._ensure()
            try:
                tls.sendall(req)
                if body:
                    tls.sendall(body)
                return self._read_response(tls)
            except Exception:
                self.close()
                if attempt == 1:
                    raise
        return 500, b""

    def close(self) -> None:
        if self._tls is not None:
            try:
                self._tls.close()
            except OSError:
                pass
            self._tls = None
        self._buf.clear()


def relay_request(relay: Relay, method: str, path: str, body: bytes = b"",
                  content_type: str = "application/octet-stream", timeout: float = 30) -> tuple[int, bytes]:
    sess = RelaySession(relay, timeout)
    try:
        return sess.request(method, path, body, content_type)
    finally:
        sess.close()


class _Flow:
    """Holds a download back to the pace of the person downloading, so the relay never has to buffer much."""

    def __init__(self, window: int):
        self.limited = window > 0
        self.free = window
        self.cancelled = False
        self.changed = threading.Condition()

    def take(self, n: int) -> bool:
        with self.changed:
            while self.limited and self.free <= 0 and not self.cancelled:
                self.changed.wait()
            self.free -= n
            return not self.cancelled

    def give(self, n: int) -> None:
        with self.changed:
            self.free += n
            self.changed.notify_all()

    def cancel(self) -> None:
        with self.changed:
            self.cancelled = True
            self.changed.notify_all()


class RelayClient:
    """Persistent RFC 6455 WebSocket client that forwards Cloudflare DO requests to 127.0.0.1:local_port."""

    def __init__(self, relay: Relay, local_port: int, tunnel_id: str, tunnel_secret: str):
        self.relay = relay
        self.local_port = local_port
        self.tunnel_id = tunnel_id
        self.tunnel_secret = tunnel_secret
        self.connected = threading.Event()
        self.last_error = ""
        self._stop = threading.Event()
        self._write_lock = threading.Lock()
        self._flows: dict[str, _Flow] = {}
        self._ws: Optional[socket.socket] = None
        self._rx_buf = bytearray()
        self._thread = threading.Thread(target=self._run, name="tdrive-relay", daemon=True)
        self._thread.start()

    def _ws_connect(self) -> socket.socket:
        ws = self.relay.dial()
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = f"/_tunnel/{quote(self.tunnel_id)}?secret={quote(self.tunnel_secret)}"
        req = (f"GET {path} HTTP/1.1\r\n"
               f"{self.relay.headers}"
               f"Upgrade: websocket\r\n"
               f"Connection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\n"
               f"Sec-WebSocket-Version: 13\r\n\r\n").encode("ascii")
        ws.sendall(req)
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = ws.recv(4096)
            if not chunk:
                raise OSError("Relay closed during WebSocket handshake")
            buf += chunk
            if len(buf) > 16384:
                raise OSError("Relay handshake response too large")
        head, rest = buf.split(b"\r\n\r\n", 1)
        status_line = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        if " 101 " not in status_line:
            ws.close()
            raise OSError("The relay key is wrong" if " 401 " in status_line else f"The relay refused: {status_line}")
        self._rx_buf = bytearray(rest)
        return ws

    def _read_exact(self, ws: socket.socket, n: int) -> bytes:
        while len(self._rx_buf) < n:
            chunk = ws.recv(max(4096, n - len(self._rx_buf)))
            if not chunk:
                raise EOFError("WebSocket closed")
            self._rx_buf.extend(chunk)
        out = bytes(self._rx_buf[:n])
        del self._rx_buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        n = len(payload)
        hdr = bytearray([0x80 | (opcode & 0x0F)])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr.extend(struct.pack("!H", n))
        else:
            hdr.append(0x80 | 127)
            hdr.extend(struct.pack("!Q", n))
        hdr.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        with self._write_lock:
            ws = self._ws
            if ws is not None:
                ws.sendall(bytes(hdr) + masked)

    def _send_json(self, obj: dict) -> None:
        self._send_frame(0x1, json.dumps(obj, separators=(",", ":")).encode("utf-8"))

    def _recv_message(self, ws: socket.socket) -> Optional[tuple[int, bytes]]:
        msg_opcode = None
        chunks: list[bytes] = []
        while True:
            b1, b2 = self._read_exact(ws, 2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                (length,) = struct.unpack("!H", self._read_exact(ws, 2))
            elif length == 127:
                (length,) = struct.unpack("!Q", self._read_exact(ws, 8))
            mask_key = self._read_exact(ws, 4) if masked else b""
            data = self._read_exact(ws, length)
            if masked:
                data = bytes(b ^ mask_key[i & 3] for i, b in enumerate(data))
            if opcode == 0x8:  # Close
                return None
            if opcode == 0x9:  # Ping
                try:
                    self._send_frame(0xA, data)
                except OSError:
                    pass
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode != 0x0:
                msg_opcode = opcode
            chunks.append(data)
            if fin:
                return msg_opcode or 0x1, b"".join(chunks)

    def _handle_req(self, msg: dict) -> None:
        req_id = msg.get("id", "")
        method = msg.get("method", "GET")
        path = msg.get("path", "/")
        headers = msg.get("headers") or {}
        conn = None
        flow = self._flows[req_id] = _Flow(int(msg.get("window") or 0))
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.local_port, timeout=300)
            conn.request(method, path, headers=headers)
            resp = conn.getresponse()
            res_headers = {}
            for k, v in resp.getheaders():
                lk = k.lower()
                if lk in ("transfer-encoding", "connection", "keep-alive", "content-encoding"):
                    continue
                res_headers[k] = v
            self._send_json({"type": "res", "id": req_id, "status": resp.status, "headers": res_headers})
            if method != "HEAD":
                id_prefix = b"D" + req_id.encode("ascii")
                while not self._stop.is_set():
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    if not flow.take(len(chunk)):
                        return
                    self._send_frame(0x2, id_prefix + chunk)
            self._send_json({"type": "end", "id": req_id})
        except Exception as exc:
            try:
                self._send_json({"type": "err", "id": req_id, "message": str(exc)[:200]})
            except Exception:
                pass
        finally:
            self._flows.pop(req_id, None)
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _ping_loop(self, ws: socket.socket, done: threading.Event) -> None:
        while not done.wait(25) and not self._stop.is_set():
            if self._ws is not ws:
                break
            try:
                self._send_json({"type": "ping"})
            except OSError:
                break

    def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            ws: Optional[socket.socket] = None
            ping_done = threading.Event()
            try:
                ws = self._ws_connect()
                self._ws = ws
                self.last_error = ""
                self.connected.set()
                backoff = 1.0
                threading.Thread(target=self._ping_loop, args=(ws, ping_done), daemon=True).start()
                while not self._stop.is_set():
                    try:
                        frame = self._recv_message(ws)
                    except socket.timeout:
                        continue
                    if frame is None:
                        break
                    opcode, payload = frame
                    if opcode == 0x1:
                        msg = json.loads(payload.decode("utf-8"))
                        if msg.get("type") == "req":
                            threading.Thread(target=self._handle_req, args=(msg,), daemon=True).start()
                            continue
                        flow = self._flows.get(msg.get("id", ""))
                        if flow is not None and msg.get("type") == "ack":
                            flow.give(int(msg.get("bytes") or 0))
                        elif flow is not None and msg.get("type") == "cancel":
                            flow.cancel()
            except Exception as exc:
                self.last_error = str(exc)
                log.debug("Relay connection dropped: %s", exc)
            finally:
                ping_done.set()
                for flow in list(self._flows.values()):
                    flow.cancel()
                if self._ws is ws:
                    self._ws = None
                if ws is not None:
                    try:
                        ws.close()
                    except OSError:
                        pass
            if not self._stop.is_set():
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 15.0)

    def close(self) -> None:
        self._stop.set()
        ws = self._ws
        if ws is not None:
            try:
                self._send_frame(0x8, b"\x03\xe8")
            except OSError:
                pass
        self._ws = None
        if ws is not None:
            try:
                ws.close()
            except OSError:
                pass

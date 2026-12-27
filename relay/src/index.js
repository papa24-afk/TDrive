import { DurableObject } from "cloudflare:workers";

const CHUNK = 512 * 1024;
const WINDOW = 4 * 1024 * 1024;
const DAY = 86400;
const ID = "[A-Za-z0-9_-]{8,64}";
const PRIVATE = new RegExp(`^/_(tunnel|publish|revoke)/(${ID})(/chunk|/meta)?$`);
const PUBLIC = new RegExp(`^/t/(${ID})(/s/.+)$`);

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/") return page("TDrive relay", "<h1>TDrive relay is running</h1><p>Add this address in TDrive under Settings, Sharing.</p>");
    if (url.pathname === "/_health") {
      const refused = await checkKey(request, env);
      return refused || Response.json({ service: "tdrive-relay", version: 1 });
    }
    let match = PRIVATE.exec(url.pathname);
    if (match) {
      const refused = await checkKey(request, env);
      if (refused) return refused;
      return env.TUNNEL.get(env.TUNNEL.idFromName(match[2])).fetch(request);
    }
    match = PUBLIC.exec(url.pathname);
    if (match) {
      if (request.method !== "GET" && request.method !== "HEAD") return text("Method not allowed", 405);
      return env.TUNNEL.get(env.TUNNEL.idFromName(match[1])).fetch(request);
    }
    return page("Not found", "<h1>Nothing here</h1><p>Check the link and try again.</p>", 404);
  },
};

async function checkKey(request, env) {
  if (!env.RELAY_KEY) return text("RELAY_KEY is not set on this relay", 503);
  if (!(await same(request.headers.get("x-relay-key") || "", env.RELAY_KEY))) return text("Wrong relay key", 401);
  return null;
}

async function same(a, b) {
  const enc = new TextEncoder();
  const [x, y] = await Promise.all([a, b].map((v) => crypto.subtle.digest("SHA-256", enc.encode(v))));
  return crypto.subtle.timingSafeEqual(x, y);
}

/** One TDrive device: its live connection, plus copies of small shares so links work while the device is off. */
export class Tunnel extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.waiting = new Map();
    this.ready = this.sql.exec("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chunks'").toArray().length > 0;
    ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair('{"type":"ping"}', '{"type":"pong"}'));
  }

  async fetch(request) {
    const url = new URL(request.url);
    const open = PUBLIC.exec(url.pathname);
    if (open) return this.serve(request, url, `/t/${open[1]}`, open[2]);
    const [, action, , part] = PRIVATE.exec(url.pathname);
    if (!(await this.owner(url.searchParams.get("secret") || ""))) return text("Wrong tunnel secret", 403);
    if (action === "tunnel") return this.connect(request);
    if (action === "publish" && part === "/chunk" && request.method === "PUT") return this.saveChunk(request, url);
    if (action === "publish" && part === "/meta" && request.method === "POST") return this.saveMeta(request);
    if (action === "revoke" && request.method === "POST") {
      this.forget(url.searchParams.get("token") || "");
      return text("ok");
    }
    return text("Not found", 404);
  }

  async owner(secret) {
    if (secret.length < 16) return false;
    if (!this.ready) {
      this.sql.exec("CREATE TABLE IF NOT EXISTS owner(secret TEXT NOT NULL)");
      this.sql.exec("CREATE TABLE IF NOT EXISTS links(token TEXT PRIMARY KEY, expires REAL NOT NULL, meta TEXT NOT NULL)");
      this.sql.exec("CREATE TABLE IF NOT EXISTS chunks(token TEXT, file_id INTEGER, idx INTEGER, added REAL, data BLOB, PRIMARY KEY(token, file_id, idx))");
      this.ready = true;
    }
    const known = this.sql.exec("SELECT secret FROM owner").toArray()[0];
    if (known) return same(secret, known.secret);
    this.sql.exec("INSERT INTO owner(secret) VALUES (?)", secret);
    return true;
  }

  connect(request) {
    if ((request.headers.get("upgrade") || "").toLowerCase() !== "websocket") return text("Expected a WebSocket", 426);
    for (const old of this.ctx.getWebSockets()) {
      this.drop(old);
      try { old.close(1000, "replaced"); } catch {}
    }
    const pair = new WebSocketPair();
    this.ctx.acceptWebSocket(pair[1]);
    pair[1].serializeAttachment({ at: Date.now() });
    return new Response(null, { status: 101, webSocket: pair[0] });
  }

  socket() {
    const live = this.ctx.getWebSockets().filter((ws) => ws.readyState === 1);
    live.sort((a, b) => (b.deserializeAttachment()?.at || 0) - (a.deserializeAttachment()?.at || 0));
    return live[0] || null;
  }

  async saveChunk(request, url) {
    const q = url.searchParams;
    const token = q.get("token") || "", file = Number(q.get("file_id")), idx = Number(q.get("idx"));
    const data = await request.arrayBuffer();
    if (!token || !Number.isInteger(file) || !Number.isInteger(idx) || idx < 0 || !data.byteLength || data.byteLength > CHUNK) {
      return text("Bad chunk", 400);
    }
    this.sql.exec("INSERT OR REPLACE INTO chunks(token, file_id, idx, added, data) VALUES (?, ?, ?, ?, ?)", token, file, idx, now(), data);
    await this.schedule();
    return text("ok");
  }

  async saveMeta(request) {
    const raw = await request.text();
    let meta;
    try { meta = JSON.parse(raw); } catch { return text("Bad details", 400); }
    if (typeof meta?.token !== "string" || !Number.isFinite(meta.expires_at)) return text("Bad details", 400);
    this.sql.exec("INSERT OR REPLACE INTO links(token, expires, meta) VALUES (?, ?, ?)", meta.token, meta.expires_at, raw);
    await this.schedule();
    return text("ok");
  }

  forget(token) {
    this.sql.exec("DELETE FROM links WHERE token = ?", token);
    this.sql.exec("DELETE FROM chunks WHERE token = ?", token);
  }

  async schedule() {
    const next = this.sql.exec("SELECT MIN(expires) AS at FROM links").one().at;
    const at = Math.min(next ?? Infinity, now() + DAY);
    await this.ctx.storage.setAlarm(Math.max(at, now() + 60) * 1000);
  }

  async alarm() {
    for (const { token } of this.sql.exec("SELECT token FROM links WHERE expires <= ?", now()).toArray()) this.forget(token);
    this.sql.exec("DELETE FROM chunks WHERE added < ? AND token NOT IN (SELECT token FROM links)", now() - DAY);
    const left = this.sql.exec("SELECT (SELECT COUNT(*) FROM links) + EXISTS(SELECT 1 FROM chunks) AS n").one().n;
    if (left) await this.schedule();
  }

  stored(token) {
    if (!this.ready) return null;
    const row = this.sql.exec("SELECT expires, meta FROM links WHERE token = ?", token).toArray()[0];
    return row && row.expires > now() ? JSON.parse(row.meta) : null;
  }

  async serve(request, url, prefix, path) {
    const token = decodeURIComponent(path.split("/")[2] || "");
    const meta = this.stored(token);
    const live = await this.forward(request, path + url.search, prefix, meta ? 10000 : 60000);
    if (live) return live;
    if (meta) return this.fromStore(request, url, `${prefix}/s/${encodeURIComponent(token)}`, path.split("/").slice(3), meta);
    return page("Not available", "<h1>This link is not available right now</h1><p>It has expired, or the sender's TDrive is offline. Try again later or ask for a new link.</p>", 404);
  }

  forward(request, path, prefix, wait) {
    const ws = this.socket();
    if (!ws) return null;
    const id = crypto.randomUUID().slice(0, 8);
    const headers = { "x-relay-prefix": prefix };
    for (const name of ["range", "if-range", "accept", "user-agent"]) {
      const value = request.headers.get(name);
      if (value) headers[name] = value;
    }
    return new Promise((resolve) => {
      const entry = { ws, resolve, writer: null, tail: Promise.resolve(), head: request.method === "HEAD" };
      entry.timer = setTimeout(() => {
        this.waiting.delete(id);
        this.tell(ws, { type: "cancel", id });
        resolve(null);
      }, wait);
      this.waiting.set(id, entry);
      if (!this.tell(ws, { type: "req", id, method: request.method, path, headers, window: WINDOW })) this.finish(id, null);
    });
  }

  tell(ws, message) {
    try { ws.send(JSON.stringify(message)); return true; } catch { return false; }
  }

  finish(id, response) {
    const entry = this.waiting.get(id);
    if (!entry) return;
    this.waiting.delete(id);
    clearTimeout(entry.timer);
    if (entry.writer) entry.tail = entry.tail.then(() => entry.writer.abort("The sender disconnected")).catch(() => {});
    else entry.resolve(response);
  }

  drop(ws) {
    for (const [id, entry] of [...this.waiting]) if (entry.ws === ws) this.finish(id, null);
  }

  webSocketMessage(ws, message) {
    if (typeof message !== "string") {
      const id = new TextDecoder().decode(new Uint8Array(message, 1, 8));
      const entry = this.waiting.get(id);
      if (!entry?.writer) return;
      const data = new Uint8Array(message, 9);
      entry.tail = entry.tail.then(() => entry.writer.write(data)).then(() => {
        this.tell(ws, { type: "ack", id, bytes: data.byteLength });
      }).catch(() => {
        if (this.waiting.delete(id)) this.tell(ws, { type: "cancel", id });
      });
      return;
    }
    let msg;
    try { msg = JSON.parse(message); } catch { return; }
    const entry = this.waiting.get(msg.id);
    if (!entry) return;
    if (msg.type === "res") {
      clearTimeout(entry.timer);
      const headers = new Headers(msg.headers);
      headers.set("cache-control", SAFE["cache-control"]);
      if ((headers.get("content-disposition") || "").startsWith("attachment")) headers.set("content-type", "application/octet-stream");
      const length = headers.get("content-length");
      if (entry.head || msg.status === 204 || msg.status === 304) {
        this.waiting.delete(msg.id);
        entry.resolve(new Response(null, { status: msg.status, headers }));
        return;
      }
      const { readable, writable } = length ? new FixedLengthStream(Number(length)) : new TransformStream();
      entry.writer = writable.getWriter();
      entry.writer.closed.catch(() => {});
      entry.resolve(new Response(readable, { status: msg.status, headers }));
    } else if (msg.type === "end") {
      this.waiting.delete(msg.id);
      if (entry.writer) entry.tail.then(() => entry.writer.close()).catch(() => {});
    } else if (msg.type === "err") {
      this.finish(msg.id, page("Something went wrong", "<h1>The sender's TDrive could not send this file</h1><p>Try again in a moment.</p>", 502));
    }
  }

  webSocketClose(ws) { this.drop(ws); }
  webSocketError(ws) { this.drop(ws); }

  fromStore(request, url, base, rest, meta) {
    const nodes = meta.nodes || {};
    const root = meta.is_dir ? nodes[meta.file_id] : { id: meta.file_id, name: meta.name, size: meta.size };
    if (!root) return missing();
    if (!rest.length) {
      if (!meta.is_dir) return filePage(meta, base);
      const folder = nodes[url.searchParams.get("folder") || meta.file_id];
      return folder?.is_dir ? folderPage(meta, nodes, folder, base) : missing();
    }
    if (rest[0] === "download" && !meta.is_dir) return this.sendFile(request, url, meta.token, root);
    if (rest[0] === "file" && meta.is_dir) {
      const node = nodes[rest[1]];
      return node && !node.is_dir ? this.sendFile(request, url, meta.token, node) : missing();
    }
    if (rest[0] === "zip" && meta.is_dir) {
      const folder = nodes[url.searchParams.get("folder") || meta.file_id];
      if (!folder?.is_dir) return missing();
      const ids = (url.searchParams.get("ids") || "").split(",").filter((v) => /^\d+$/.test(v));
      return this.sendZip(request, meta.token, nodes, folder, ids.length ? ids : folder.children);
    }
    return missing();
  }

  *read(token, file, start, end) {
    for (let idx = Math.floor(start / CHUNK); idx * CHUNK <= end; idx++) {
      const row = this.sql.exec("SELECT data FROM chunks WHERE token = ? AND file_id = ? AND idx = ?", token, file, idx).toArray()[0];
      if (!row) throw new Error("A stored piece is missing");
      const from = idx * CHUNK;
      yield new Uint8Array(row.data).subarray(Math.max(0, start - from), Math.min(CHUNK, end + 1 - from));
    }
  }

  sendFile(request, url, token, node) {
    const type = TYPES[extension(node.name)];
    const inline = url.searchParams.get("inline") === "1" && type;
    const headers = {
      ...SAFE,
      "accept-ranges": "bytes",
      "content-type": inline ? type : "application/octet-stream",
      "content-disposition": `${inline ? "inline" : "attachment"}; filename*=UTF-8''${encodeURIComponent(node.name)}`,
    };
    const size = node.size;
    let start = 0, end = size - 1, status = 200;
    const range = /^bytes=(\d*)-(\d*)$/.exec(request.headers.get("range") || "");
    if (range && (range[1] || range[2])) {
      if (range[1]) {
        start = Number(range[1]);
        if (range[2]) end = Math.min(end, Number(range[2]));
      } else start = Math.max(0, size - Number(range[2]));
      if (start > end) return new Response(null, { status: 416, headers: { "content-range": `bytes */${size}` } });
      status = 206;
      headers["content-range"] = `bytes ${start}-${end}/${size}`;
    }
    return stream(request, size ? this.read(token, node.id, start, end) : [], end - start + 1, status, headers);
  }

  sendZip(request, token, nodes, folder, ids) {
    const files = [], seen = new Set();
    const walk = (id, path) => {
      const node = nodes[id];
      if (!node || seen.has(node.id)) return;
      seen.add(node.id);
      const name = path + node.name;
      if (node.is_dir) for (const child of node.children) walk(child, `${name}/`);
      else files.push({ node, name: new TextEncoder().encode(name) });
    };
    for (const id of ids) walk(id, "");
    if (!files.length) return missing();
    const total = files.reduce((sum, f) => sum + 92 + 2 * f.name.length + f.node.size, 22);
    return stream(request, this.zip(token, files), total, 200, {
      ...SAFE,
      "content-type": "application/zip",
      "content-disposition": `attachment; filename*=UTF-8''${encodeURIComponent(folder.name)}.zip`,
    });
  }

  *zip(token, files) {
    const central = [];
    let offset = 0;
    for (const { node, name } of files) {
      const local = record(30, [[0, 4, 0x04034b50], [4, 2, 20], [6, 2, 0x0808], [12, 2, 33], [26, 2, name.length]]);
      yield local;
      yield name;
      let crc = 0xffffffff;
      for (const piece of node.size ? this.read(token, node.id, 0, node.size - 1) : []) {
        for (let i = 0; i < piece.length; i++) crc = CRC[(crc ^ piece[i]) & 255] ^ (crc >>> 8);
        yield piece;
      }
      crc = (crc ^ 0xffffffff) >>> 0;
      yield record(16, [[0, 4, 0x08074b50], [4, 4, crc], [8, 4, node.size], [12, 4, node.size]]);
      central.push(record(46, [[0, 4, 0x02014b50], [4, 2, 20], [6, 2, 20], [8, 2, 0x0808], [14, 2, 33], [16, 4, crc],
        [20, 4, node.size], [24, 4, node.size], [28, 2, name.length], [42, 4, offset]]), name);
      offset += 46 + name.length + node.size;
    }
    yield* central;
    const size = central.reduce((sum, c) => sum + c.length, 0);
    yield record(22, [[0, 4, 0x06054b50], [8, 2, files.length], [10, 2, files.length], [12, 4, size], [16, 4, offset]]);
  }
}

const CRC = Uint32Array.from({ length: 256 }, (_, n) => {
  for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
  return n;
});

function record(size, fields) {
  const out = new Uint8Array(size), view = new DataView(out.buffer);
  for (const [at, width, value] of fields) width === 4 ? view.setUint32(at, value, true) : view.setUint16(at, value, true);
  return out;
}

function stream(request, pieces, length, status, headers) {
  headers["content-length"] = String(length);
  if (request.method === "HEAD") return new Response(null, { status, headers });
  const { readable, writable } = new FixedLengthStream(length);
  (async () => {
    const writer = writable.getWriter();
    try {
      for (const piece of pieces) await writer.write(piece);
      await writer.close();
    } catch (e) {
      await writer.abort(e).catch(() => {});
    }
  })();
  return new Response(readable, { status, headers });
}

const SAFE = {
  "cache-control": "no-store, no-transform", "referrer-policy": "no-referrer", "x-robots-tag": "noindex", "x-content-type-options": "nosniff",
};
const TYPES = {
  png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", webp: "image/webp", bmp: "image/bmp",
  mp4: "video/mp4", m4v: "video/mp4", webm: "video/webm", mov: "video/quicktime", mp3: "audio/mpeg", m4a: "audio/mp4",
  wav: "audio/wav", ogg: "audio/ogg", flac: "audio/flac", pdf: "application/pdf", txt: "text/plain; charset=utf-8",
  md: "text/plain; charset=utf-8", csv: "text/plain; charset=utf-8", json: "text/plain; charset=utf-8", log: "text/plain; charset=utf-8",
};

const now = () => Date.now() / 1000;
const extension = (name) => (name.includes(".") ? name.split(".").pop().toLowerCase() : "");
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const text = (body, status = 200) => new Response(body, { status, headers: SAFE });
const missing = () => page("Not found", "<h1>That file is not part of this link</h1>", 404);

function human(n) {
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (n >= 1024 && i < 3) { n /= 1024; i++; }
  return `${i ? n.toFixed(1) : n} ${units[i]}`;
}

function brand(meta, what) {
  const s = meta.sender || {};
  const photo = /^[A-Za-z0-9+/=]+$/.test(s.photo_b64 || "") ? `<img src="data:image/jpeg;base64,${s.photo_b64}" alt="">` : LOGO;
  return `<div class="brand">${photo}<span><b>${esc(s.name || "TDrive")}</b> shared a ${what} with you</span></div>`;
}

const expiry = (meta) => `<p class="note">Available until ${esc(new Date(meta.expires_at * 1000).toUTCString().slice(5, 22))} UTC</p>`;
const viewable = (name) => Boolean(TYPES[extension(name)]);

function filePage(meta, base) {
  const view = viewable(meta.name) ? `<a class="btn quiet" href="${base}/download?inline=1" target="_blank">Preview</a>` : "";
  return page(meta.name, `${brand(meta, "file")}<h1>${esc(meta.name)}</h1><p>${human(meta.size)}</p>
    <div class="row">${view}<a class="btn" href="${base}/download">Download</a></div>${expiry(meta)}`);
}

function folderPage(meta, nodes, folder, base) {
  const up = folder.id !== meta.file_id ? `<a class="item" href="${base}?folder=${folder.parent_id}">Back</a>` : "";
  const items = folder.children.map((id) => nodes[id]).filter(Boolean).map((n) => n.is_dir
    ? `<a class="item" href="${base}?folder=${n.id}"><span>${esc(n.name)}</span><i>Folder</i></a>`
    : `<div class="item">${viewable(n.name) ? `<a href="${base}/file/${n.id}?inline=1" target="_blank">${esc(n.name)}</a>` : `<span>${esc(n.name)}</span>`}
       <i>${human(n.size)}</i><a class="get" href="${base}/file/${n.id}">Download</a></div>`).join("");
  return page(folder.name, `${brand(meta, "folder")}<h1>${esc(folder.name)}</h1><div class="list">${up}${items || "<p>This folder is empty.</p>"}</div>
    <a class="btn" href="${base}/zip?folder=${folder.id}">Download all (ZIP)</a>${expiry(meta)}`, 200, true);
}

const LOGO = `<svg width="28" height="28" viewBox="0 0 64 64"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2D8CFF"/><stop offset=".55" stop-color="#3F6BFF"/><stop offset="1" stop-color="#7A4DFF"/></linearGradient></defs><rect x="2" y="2" width="60" height="60" rx="15" fill="url(#g)"/><g fill="#fff"><circle cx="22.5" cy="36.5" r="9.5"/><circle cx="33.5" cy="28.5" r="13"/><circle cx="44.5" cy="36.5" r="8.5"/><rect x="13" y="34" width="40" height="12" rx="6"/></g><path d="M29.6 35.4v-2.3a3.9 4.7 0 0 1 7.8 0v2.3" fill="none" stroke="#4558FF" stroke-width="2.3"/><rect x="27.4" y="34.6" width="12.2" height="9.2" rx="2.2" fill="#4558FF"/></svg>`;

function page(title, body, status = 200, wide = false) {
  return new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>${esc(title)}</title><style>*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;background:#1e1e1e;color:#fff;font:15px/1.5 "Segoe UI",system-ui,sans-serif}
.card{width:100%;max-width:${wide ? 720 : 440}px;padding:32px;background:#252527;border:1px solid #323235;border-radius:20px;text-align:center}
h1{margin:0 0 6px;font-size:20px;overflow-wrap:anywhere}p{margin:0 0 20px;color:#a1a1a6}.note{margin:18px 0 0;font-size:13px}
.brand{display:flex;gap:10px;align-items:center;justify-content:center;margin-bottom:24px;color:#a1a1a6}.brand img{width:28px;height:28px;border-radius:50%}.brand b{color:#fff}
.row{display:flex;gap:10px}.btn{flex:1;display:block;padding:12px;border-radius:12px;background:#0a84ff;color:#fff;font-weight:600;text-decoration:none}.quiet{background:#38383c}
.list{margin:18px 0;text-align:left;border-top:1px solid #323235}.item{display:flex;gap:12px;align-items:center;padding:11px 4px;border-bottom:1px solid #323235;color:#fff;text-decoration:none}
.item>:first-child{flex:1;min-width:0;overflow-wrap:anywhere;color:#fff;text-decoration:none}.item i{color:#a1a1a6;font-style:normal;font-size:13px;white-space:nowrap}.get{color:#409cff;text-decoration:none}</style></head>
<body><main class="card">${body}</main></body></html>`, {
    status,
    headers: { ...SAFE, "content-type": "text/html; charset=utf-8", "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'" },
  });
}

"""Bridge between the Android UI (Kotlin through Chaquopy) and the TDrive engine.

The phone works read-only on a copy of the index restored from the encrypted backup in Saved Messages:
it browses, previews, streams and downloads, and never writes to the index or deletes anything in Telegram.
"""

import asyncio
import base64
import glob
import http.client
import json
import logging
import os
import queue
import secrets
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import quote
from xml.sax.saxutils import escape

log = logging.getLogger("tdrive.mobile")
_state = {
    "engine": None, "server": None, "port": 0, "jobs": {},
    "links": {}, "tunnel": None, "tunnel_id": "", "tunnel_secret": "",
    "lock": threading.Lock(),
}
_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex",
    "X-Content-Type-Options": "nosniff",
}


@dataclass
class _ShareLink:
    token: str
    file_id: int
    name: str
    size: int
    expires_at: float
    is_dir: bool = False
    created_at: float = field(default_factory=time.time)
    revoked: bool = False
    published: bool = False

    @property
    def active(self) -> bool:
        return not self.revoked and time.time() < self.expires_at


def _human(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>{title}</title><style>
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#1E1E1E;color:#fff;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}}
.card{{width:min(440px,92vw);background:#252527;border:1px solid #323235;border-radius:20px;padding:36px 32px;
text-align:center;box-shadow:0 24px 60px rgba(0,0,0,.45)}}.brand{{color:#A1A1A6;font-size:14px;margin-bottom:22px}}
.brand b{{color:#fff}}h1{{font-size:19px;font-weight:600;margin:0 0 6px;word-break:break-word}}
.meta{{color:#A1A1A6;font-size:14px;margin-bottom:26px}}a.btn{{display:block;background:#0A84FF;color:#fff;
text-decoration:none;font-weight:600;font-size:15px;padding:14px;border-radius:12px}}
.timer{{margin-top:16px;color:#A1A1A6;font-size:13px}}.gone h1{{color:#FF453A}}
.list{{text-align:left;margin:18px 0 8px;max-height:52vh;overflow:auto;border-top:1px solid #323235}}
.row{{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 12px 10px 4px;border-bottom:1px solid #2F2F33;min-width:max-content}}
.row a{{color:#fff;text-decoration:none;font-size:14px;white-space:nowrap;flex:1}}
.row .sz{{color:#A1A1A6;font-size:12px;white-space:nowrap}}
.dl{{background:#0A84FF;color:#fff !important;padding:6px 12px;border-radius:8px;font-size:12px !important;font-weight:600;flex:0 0 auto !important}}
.crumbs{{color:#A1A1A6;font-size:13px;margin-bottom:10px}}.crumbs a{{color:#409CFF;text-decoration:none}}
.bar{{display:flex;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-top:12px}}
.bar label{{display:flex;align-items:center;gap:6px;font-size:13px;color:#A1A1A6;cursor:pointer}}
.zbtn{{background:#323236;color:#fff;border:1px solid #444;border-radius:10px;padding:9px 14px;font-size:13px;font-weight:600;cursor:pointer;text-decoration:none}}
.zbtn.p{{background:#0A84FF;border-color:#0A84FF}}.zbtn:disabled{{opacity:.45;cursor:default}}
.chk{{width:16px;height:16px;accent-color:#0A84FF;cursor:pointer;flex:0 0 auto}}
.pv-bg{{position:fixed;inset:0;background:rgba(0,0,0,.84);display:none;align-items:center;justify-content:center;z-index:99;padding:20px}}
.pv-bg.open{{display:flex}}.pv-bg.fs{{padding:0}}.pv-bg.fs .pv-box{{width:100vw;height:100vh;max-height:100vh;border-radius:0}}.pv-bg.fs .pv-body img,.pv-bg.fs .pv-body video,.pv-bg.fs .pv-body iframe,.pv-bg.fs .pv-body pre{{max-height:calc(100vh - 80px);height:calc(100vh - 80px)}}.pv-ctl{{display:flex;align-items:center;gap:6px;flex-wrap:wrap}}.pv-box{{background:#1E1E20;border:1px solid #38383C;border-radius:16px;width:min(920px,96vw);
max-height:92vh;display:flex;flex-direction:column;overflow:hidden}}
.pv-top{{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border-bottom:1px solid #323235}}
.pv-top b{{font-size:14px;word-break:break-word;text-align:left}}.pv-body{{flex:1;display:flex;align-items:center;
justify-content:center;min-height:280px;max-height:78vh;overflow:auto;background:#111}}
.pv-body img,.pv-body video{{max-width:100%;max-height:76vh}}.pv-body iframe{{width:100%;height:74vh;border:0;background:#fff}}</style></head><body>{body}</body></html>"""

_PREVIEW_MODAL = (
    '<div class="pv-bg" id="pv" onclick="if(event.target===this)closePv()">'
    '<div class="pv-box" id="pvbox"><div class="pv-top"><b id="pv-t"></b>'
    '<div class="pv-ctl">'
    '<button class="zbtn" id="pvprev" onclick="stepPv(-1)" title="Previous">&#9664;</button>'
    '<button class="zbtn" id="pvnext" onclick="stepPv(1)" title="Next">&#9654;</button>'
    '<button class="zbtn" onclick="zoomPv(-25)" title="Zoom out">-</button>'
    '<button class="zbtn" id="pvz" onclick="zoomPv(0)" title="Reset zoom">100%</button>'
    '<button class="zbtn" onclick="zoomPv(25)" title="Zoom in">+</button>'
    '<button class="zbtn" id="pvfs" onclick="fsPv()" title="Fullscreen">&#9974;</button>'
    '<a class="dl" id="pv-dl" href="#">Download</a>'
    '<button class="zbtn" onclick="closePv()">Close</button></div></div>'
    '<div class="pv-body" id="pv-b"></div></div></div>'
    '<script>var pvZoom=100,pvList=[],pvIdx=-1;'
    'function collectPv(){pvList=Array.from(document.querySelectorAll(".row a[onclick*=openPv]")).map(a=>({u:a.href,n:a.textContent}))}'
    'function applyZoom(){document.getElementById("pvz").textContent=pvZoom+"%";var b=document.getElementById("pv-b"),fc=b.firstElementChild;if(!fc)return;var s=pvZoom/100;'
    'if(fc.tagName==="DIV"||fc.tagName==="PRE"){fc.style.transform="scale("+s+")";fc.style.transformOrigin="top center"}'
    'else if(fc.tagName==="IMG"||fc.tagName==="VIDEO"){fc.style.transform="scale("+s+")";fc.style.transformOrigin="center center"}'
    'else if(fc.tagName==="IFRAME"){fc.style.width=(100/s)+"%";fc.style.height=(74/s)+"vh";fc.style.transform="scale("+s+")";fc.style.transformOrigin="top left"}}'
    'function zoomPv(d){pvZoom=d===0?100:Math.max(50,Math.min(250,pvZoom+d));applyZoom()}'
    'function fsPv(){var bg=document.getElementById("pv"),box=document.getElementById("pvbox");var isFs=bg.classList.toggle("fs");'
    'document.getElementById("pvfs").textContent=isFs?"Exit":"\\u26F6";'
    'if(isFs&&box.requestFullscreen){box.requestFullscreen().catch(()=>{})}else if(!isFs&&document.fullscreenElement){document.exitFullscreen().catch(()=>{})}}'
    'function stepPv(d){var ni=pvIdx+d;if(ni>=0&&ni<pvList.length)openPv(pvList[ni].u,pvList[ni].n)}'
    'document.addEventListener("keydown",function(e){if(!document.getElementById("pv").classList.contains("open"))return;'
    'if(e.key==="Escape")closePv();else if(e.key==="ArrowLeft")stepPv(-1);else if(e.key==="ArrowRight")stepPv(1)});'
    'async function unzipDocx(buf){var u8=new Uint8Array(buf),dv=new DataView(buf);var eocd=-1;'
    'for(var i=u8.length-22;i>=Math.max(0,u8.length-65557);i--){if(dv.getUint32(i,true)===0x06054b50){eocd=i;break}}'
    'if(eocd<0)throw 0;var cdOff=dv.getUint32(eocd+16,true),cdCnt=dv.getUint16(eocd+10,true),p=cdOff,dec=new TextDecoder();'
    'for(var k=0;k<cdCnt;k++){if(dv.getUint32(p,true)!==0x02014b50)break;'
    'var comp=dv.getUint16(p+10,true),csz=dv.getUint32(p+20,true),nl=dv.getUint16(p+28,true),el=dv.getUint16(p+30,true),cl=dv.getUint16(p+32,true),lh=dv.getUint32(p+42,true);'
    'var name=dec.decode(u8.subarray(p+46,p+46+nl));p+=46+nl+el+cl;'
    'if(name==="word/document.xml"){var lnl=dv.getUint16(lh+26,true),lel=dv.getUint16(lh+28,true),ds=lh+30+lnl+lel,raw=u8.subarray(ds,ds+csz);'
    'if(comp===0)return dec.decode(raw);if(comp===8)return await new Response(new Blob([raw]).stream().pipeThrough(new DecompressionStream("deflate-raw"))).text();throw 0}}throw 0}'
    'function renderDocxXml(xmlStr){var doc=new DOMParser().parseFromString(xmlStr,"text/xml"),sheet=document.createElement("div");'
    'sheet.style.cssText="background:#fff;color:#111;padding:28px 32px;border-radius:8px;width:min(760px,100%);max-height:74vh;overflow:auto;text-align:left;line-height:1.55;font-size:14px";'
    'var body=doc.getElementsByTagNameNS("*","body")[0]||doc.documentElement;'
    'for(var c=body.firstElementChild;c;c=c.nextElementSibling){var ln=c.localName;'
    'if(ln==="p"){var ps=c.getElementsByTagNameNS("*","pStyle")[0],sv=ps?(ps.getAttribute("w:val")||ps.getAttribute("val")||""):"";'
    'var el=/Heading1|Title/i.test(sv)?document.createElement("h2"):/Heading/i.test(sv)?document.createElement("h3"):document.createElement("p");el.style.margin="0 0 10px";'
    'var runs=c.getElementsByTagNameNS("*","r");for(var ri=0;ri<runs.length;ri++){var r=runs[ri],txt="",ts=r.getElementsByTagNameNS("*","t");'
    'for(var ti=0;ti<ts.length;ti++)txt+=ts[ti].textContent;if(!txt)continue;var sp=document.createElement("span");'
    'if(r.getElementsByTagNameNS("*","b").length)sp.style.fontWeight="700";if(r.getElementsByTagNameNS("*","i").length)sp.style.fontStyle="italic";'
    'sp.textContent=txt;el.appendChild(sp)}if(el.textContent.trim())sheet.appendChild(el)}'
    'else if(ln==="tbl"){var tbl=document.createElement("table");tbl.style.cssText="border-collapse:collapse;width:100%;margin:10px 0;font-size:13px";'
    'var trs=c.getElementsByTagNameNS("*","tr");for(var r2=0;r2<trs.length;r2++){var tr=document.createElement("tr"),tcs=trs[r2].getElementsByTagNameNS("*","tc");'
    'for(var c2=0;c2<tcs.length;c2++){var td=document.createElement("td");td.style.cssText="border:1px solid #d0d0d5;padding:6px 8px;vertical-align:top";td.textContent=tcs[c2].textContent;tr.appendChild(td)}'
    'tbl.appendChild(tr)}sheet.appendChild(tbl)}}return sheet}'
    'function pvKind(n){var e=(n.split(".").pop()||"").toLowerCase();'
    'if(["png","jpg","jpeg","gif","webp","bmp","svg"].indexOf(e)>=0)return"img";'
    'if(["mp4","webm","mov","m4v"].indexOf(e)>=0)return"vid";'
    'if(["mp3","wav","ogg","m4a","flac","aac"].indexOf(e)>=0)return"aud";'
    'if(e==="docx")return"docx";'
    'if(["doc","xls","xlsx","ppt","pptx","odt","ods","odp","rtf"].indexOf(e)>=0)return"office";'
    'if(["pdf","txt","md","json","csv","log","xml","html","css","js","py"].indexOf(e)>=0)return"doc";return""}'
    'function openPv(u,n){try{collectPv();pvIdx=pvList.findIndex(x=>x.u===u);var hasNav=pvList.length>1;'
    'var prevB=document.getElementById("pvprev"),nextB=document.getElementById("pvnext");'
    'prevB.style.display=hasNav?"":"none";nextB.style.display=hasNav?"":"none";'
    'prevB.disabled=pvIdx<=0;nextB.disabled=pvIdx<0||pvIdx>=pvList.length-1;'
    'pvZoom=100;document.getElementById("pvz").textContent="100%";var k=pvKind(n);'
    'document.getElementById("pv-t").textContent=n;document.getElementById("pv-dl").href=u;'
    'var b=document.getElementById("pv-b"),iu=u+(u.indexOf("?")>=0?"&":"?")+"inline=1";b.innerHTML="";'
    'if(k==="img"){var el=document.createElement("img");el.src=iu;b.appendChild(el)}'
    'else if(k==="vid"){var el=document.createElement("video");el.controls=true;el.autoplay=true;el.src=iu;b.appendChild(el)}'
    'else if(k==="aud"){var el=document.createElement("audio");el.controls=true;el.autoplay=true;el.style.width="100%";el.src=iu;b.appendChild(el)}'
    'else if(k==="docx"){b.innerHTML="<pre style=\\"color:#E5E5EA\\">Loading document...</pre>";fetch(iu).then(r=>r.arrayBuffer()).then(unzipDocx).then(xml=>{b.innerHTML="";b.appendChild(renderDocxXml(xml));applyZoom()}).catch(()=>{b.innerHTML="";var el=document.createElement("iframe");el.src="https://view.officeapps.live.com/op/embed.aspx?src="+encodeURIComponent(new URL(iu,location.href).href);b.appendChild(el)})}'
    'else if(k==="office"){var el=document.createElement("iframe");el.src="https://view.officeapps.live.com/op/embed.aspx?src="+encodeURIComponent(new URL(iu,location.href).href);b.appendChild(el)}'
    'else if(k==="doc"){var el=document.createElement("iframe");el.src=iu;b.appendChild(el)}'
    'else{var wrap=document.createElement("div");wrap.style.textAlign="center";wrap.style.padding="24px";'
    'var msg=document.createElement("div");msg.style.color="#A1A1A6";msg.style.marginBottom="14px";'
    'msg.textContent="Preview is not available for this file type.";var btn=document.createElement("a");'
    'btn.className="zbtn p";btn.href=u;btn.textContent="Download file";wrap.appendChild(msg);wrap.appendChild(btn);b.appendChild(wrap)}'
    'document.getElementById("pv").classList.add("open")}catch(err){}return false}'
    'function closePv(){var bg=document.getElementById("pv");bg.classList.remove("open","fs");'
    'document.getElementById("pvfs").textContent="\\u26F6";if(document.fullscreenElement){document.exitFullscreen().catch(()=>{})}'
    'document.getElementById("pv-b").innerHTML=""}</script>'
)


def _use_bundled_openssl(native_dir: str):
    """Lets Telethon use the app's own OpenSSL for fast MTProto encryption instead of pure-Python AES."""
    import ctypes
    import ctypes.util

    candidates = ["libcrypto_python.so", "libssl_python.so"]
    for d in [native_dir] + sys.path:
        if d and os.path.isdir(d):
            candidates += sorted(glob.glob(os.path.join(d, "libcrypto*.so")))
            candidates += sorted(glob.glob(os.path.join(d, "libssl*.so")))
    try:
        import hashlib  # noqa: F401  loads the OpenSSL that Python itself was built with
        import ssl  # noqa: F401
        with open("/proc/self/maps") as maps:
            for line in maps:
                path = line.split()[-1] if "/" in line else ""
                base = os.path.basename(path)
                if path.endswith(".so") and ("crypto" in base or base.startswith("libssl") or "_rust" in base):
                    candidates.append(base if "!/" in path else path)
    except Exception:
        pass
    seen = set()
    for path in candidates:
        if path in seen or ("/" in path and not os.path.exists(path)):
            continue
        seen.add(path)
        try:
            lib = ctypes.CDLL(path)
            lib.AES_ige_encrypt
            lib.AES_set_decrypt_key
            lib.AES_set_encrypt_key
        except (OSError, AttributeError):
            continue
        original = ctypes.util.find_library
        ctypes.util.find_library = lambda name, _o=original, _p=path: _p if name == "ssl" else _o(name)
        log.info("Fast MTProto encryption using %s", path)
        return path
    log.warning("No OpenSSL with AES-IGE found; Telethon will use slow pure-Python encryption (checked %d libraries)",
                len(seen))
    return None


def _engine():
    eng = _state["engine"]
    if eng is None:
        raise RuntimeError("TDrive is not initialised")
    return eng


def _run(coro, timeout=120):
    return _engine().run_sync(coro, timeout=timeout)


def init(files_dir: str, native_dir: str = "", demo: bool = False) -> str:
    if _state["engine"] is not None:
        return json.dumps({"openssl": True})
    logging.basicConfig(level=logging.INFO)
    started = time.perf_counter()
    openssl = _use_bundled_openssl(native_dir)
    _state["openssl"] = openssl
    from tdrive.config import Settings
    from tdrive.engine import Engine

    base = Path(files_dir) / "tdrive"
    base.mkdir(parents=True, exist_ok=True)
    settings = Settings.load(base)
    settings.download_workers = 3
    settings.cache_chunks = 3
    eng = Engine(base, settings, demo=demo, read_only=True)
    eng.start()
    _state["engine"] = eng
    _load_shares()
    if _state["links"] and not demo:
        threading.Thread(target=_resume_share_tunnel, name="tdrive-share-resume", daemon=True).start()
    log.info("init took %.2fs (fast encryption: %s)", time.perf_counter() - started, bool(openssl))
    return json.dumps({"openssl": bool(openssl)})


def status() -> str:
    eng = _engine()
    if eng.demo:
        pass
    elif eng.api_credentials() is None:
        return "need_api"
    elif not _connect_fresh_if_needed(eng):
        return "need_login"
    if eng.cipher is None or eng.db is None:
        return "need_unlock_existing" if eng.vault.exists() else "need_unlock_new"
    return "ready"


def _connect_fresh_if_needed(eng) -> bool:
    try:
        return bool(_run(eng.connect(), timeout=60))
    except Exception as e:
        if "reused" not in str(e) and "logging out" not in str(e):
            raise
        eng.client = None
        return bool(_run(eng.connect(), timeout=60))


def connect() -> bool:
    return _connect_fresh_if_needed(_engine())


def set_api(api_id: str, api_hash: str) -> None:
    eng = _engine()
    if not api_id.strip().isdigit():
        raise ValueError("The API ID is the number shown on my.telegram.org")
    if len(api_hash.strip()) != 32:
        raise ValueError("The API hash is the 32 letters and numbers shown on my.telegram.org")
    eng.settings.api_id = int(api_id)
    eng.settings.api_hash = api_hash.strip()
    eng.settings.save(eng.base)
    eng.client = None



def send_code(phone: str) -> None:
    _run(_engine().send_code(phone.strip()), timeout=60)


def sign_in_code(code: str) -> str:
    return "ok" if _run(_engine().sign_in_code(code.strip()), timeout=60) else "password"


def sign_in_password(password: str) -> None:
    _run(_engine().sign_in_password(password), timeout=60)


def account() -> str:
    eng = _engine()
    try:
        profile = _run(eng.account_profile(), timeout=30)
    except Exception:
        return json.dumps({"name": "", "phone": "", "username": ""})
    profile.pop("photo", None)
    return json.dumps(profile)


def _unlock_impl(password: str) -> str:
    """Unlocks with the TDrive password. On a fresh phone this first restores the index backup from Telegram."""
    if not password:
        raise ValueError("Enter your TDrive password")
    eng = _engine()
    if not eng.demo:
        _connect_fresh_if_needed(eng)
    if eng.vault.exists():
        _run(eng.unlock(password), timeout=120)
        _run(eng.open_storage(), timeout=120)
    else:
        _run(eng.restore_index(password), timeout=420)
        _run(eng.open_storage(), timeout=120)
    _state["password"] = password
    _start_server()
    _start_journal_worker()
    return "ready"


def create_fresh(password: str) -> str:
    """Creates a brand-new TDrive vault and index when no PC backup exists yet."""
    if not password:
        raise ValueError("Enter a TDrive password")
    eng = _engine()
    if not eng.demo:
        _run(eng.connect(), timeout=30)
    _run(eng.create_vault(password), timeout=60)
    _run(eng.open_storage(), timeout=60)
    (eng.base / "phone_primary").write_text("1")
    _state["password"] = password
    _start_journal_worker()
    if not eng.demo:
        try:
            _run(eng.backup_index(), timeout=45)
        except Exception as e:
            log.warning("Initial index backup failed: %s", e)
    _start_server()
    return "ready"


def _refresh_impl() -> bool:
    """Picks up the newest index backup from the computer, then re-adds what devices announced since."""
    eng = _engine()
    if eng.demo is False and eng.client is not None and not eng.client.is_connected():
        _run(eng.connect(), timeout=30)
    announce_all()
    flush_journal()
    changed = bool(_run(eng.refresh_index(_state.get("password")), timeout=180))
    added = _run(eng.import_journal(), timeout=120)
    return changed or added > 0


def _record(rec) -> dict:
    from tdrive.categories import category_of

    return {"id": rec.id, "name": rec.name, "size": rec.size, "dir": rec.is_dir, "modified": rec.modified_at,
            "mime": rec.mime or "", "kind": "folder" if rec.is_dir else (category_of(rec.name) or "file"),
            "starred": rec.starred, "broken": rec.broken, "parent": rec.parent_id or 0}


def _location(rec) -> str:
    db = _engine().db
    folder = db.path_of(rec.parent_id) if rec.parent_id else "/"
    return "My Drive" if folder == "/" else "My Drive" + folder.replace("/", " / ")


def _list_folder_impl(folder_id: int) -> str:
    db = _engine().db
    folder = db.get(folder_id) or db.get(1)
    chain = [{"id": a.id, "name": a.name or "My Drive"} for a in db.ancestors(folder.id)]
    return json.dumps({"path": chain, "items": [_record(r) for r in db.children(folder.id)]})


def _list_section_impl(section: str) -> str:
    db = _engine().db
    if section == "recent":
        records = db.list_recent()
    elif section == "starred":
        records = db.list_starred()
    elif section.startswith("cat:"):
        records = db.list_category(section[4:])
    elif section == "gallery":
        records = sorted(db.list_category("photos") + db.list_category("videos"),
                         key=lambda r: r.modified_at, reverse=True)
    else:
        records = []
    items = []
    for r in records:
        item = _record(r)
        item["location"] = _location(r)
        items.append(item)
    return json.dumps({"items": items})


def _search_impl(query: str) -> str:
    db = _engine().db
    items = []
    for r in db.search(query.strip()):
        item = _record(r)
        item["location"] = _location(r)
        items.append(item)
    return json.dumps({"items": items})


def usage() -> str:
    db = _engine().db
    used, count = db.usage()
    cats = {k: {"count": c, "size": s} for k, (c, s) in db.category_usage().items()}
    return json.dumps({"used": used, "files": count, "categories": cats})


def thumbnail(file_id: int):
    return _engine().db.thumbnail(file_id)


def stream_url(file_id: int) -> str:
    _start_server()
    return f"http://127.0.0.1:{_state['port']}/f/{file_id}"


def _backup_files() -> list:
    eng = _engine()
    root = eng.db.resolve_path("/Phone backup")
    out = []
    if root is None or not root.is_dir:
        return out
    stack = [(root, [])]
    while stack:
        folder, trail = stack.pop()
        for rec in eng.db.children(folder.id):
            if rec.is_dir:
                stack.append((rec, trail + [rec.name]))
            elif rec.status == "ready" and not rec.broken:
                out.append({"id": rec.id, "name": rec.name, "size": rec.size,
                            "album": trail[-1] if len(trail) > 1 else (trail[0] if trail else "Phone backup")})
    return out


def backed_up_names() -> str:
    """Every "name:size" already in My Drive / Phone backup, from any phone, so nothing uploads twice."""
    return json.dumps(sorted({f"{f['name']}:{f['size']}" for f in _backup_files()}))


def backup_files() -> str:
    """Backed-up photos and videos, for putting them back on a phone."""
    return json.dumps({"items": _backup_files()})


def _gdrive(service: str = ""):
    """The no-sign-in reader for a service, made on the engine's loop so its connections live there.

    Without a service, the one the last opened link belongs to."""
    service = service or _state.get("link_service", "google")
    _state["link_service"] = service
    slot = "gdrive" if service == "google" else "links_" + service
    drive = _state.get(slot)
    if drive is None:
        from tdrive.links import make_reader

        async def make():
            return make_reader(service)
        drive = _run(make(), timeout=30)
        _state[slot] = drive
    return drive


def _gmeta(meta: dict) -> dict:
    return {"id": meta["id"], "name": meta.get("name", ""), "mimeType": meta.get("mimeType", ""),
            "size": int(meta.get("size") or -1)}


def gdrive_open(url: str) -> str:
    """Opens a Google Drive, OneDrive or iCloud share link. A folder comes back to be browsed; a file can be imported
    right away."""
    from tdrive.gdrive import FOLDER
    from tdrive.links import SERVICE_NAMES, link_service, resolve_link

    _engine()
    service = link_service(url)
    _sources, _files, name, meta = _run(resolve_link(_gdrive(service), url.strip()), timeout=90)
    return json.dumps({"name": name, "folder": meta.get("mimeType") == FOLDER, "meta": _gmeta(meta),
                       "service": SERVICE_NAMES[service]})


def gdrive_children(folder_id: str) -> str:
    from tdrive.gdrive import importable

    items = _run(_gdrive().children(folder_id), timeout=90)
    return json.dumps([_gmeta(m) for m in items if importable(m)])


def gdrive_import(tree: str) -> None:
    """Copies the ticked part of a shared link into TDrive, then tells the computer about it.

    tree is a JSON list of {"meta", "state": "all" | "some" | "none", "children"} nodes."""
    from tdrive.gdrive import GoogleMove, picked

    eng = _engine()
    move = _state.get("gmove")
    if move is not None and move.progress.phase in ("scanning", "asking", "moving"):
        raise RuntimeError("An import is already running")
    sources, files = picked(json.loads(tree))
    if not sources and not files:
        raise ValueError("Tick at least one folder or file")
    move = GoogleMove(eng, _gdrive(), sources, False, files=files, export_native=True, ask=True)
    before = {k: e["tdrive_id"] for k, e in move.state.items()}
    _state["gmove"] = move

    async def go():
        try:
            await move.run()
        finally:
            ids = [e["tdrive_id"] for k, e in move.state.items() if before.get(k) != e["tdrive_id"]]
            for start in range(0, len(ids), 200):
                try:
                    await eng.send_journal(ids[start:start + 200])
                except Exception as e:
                    log.warning("Could not tell the computer about imported files yet: %s", e)
                    with _state["lock"]:
                        _state["folders"] = ids[start:] + _state.get("folders", [])
                    break

    eng.submit(go())


def gdrive_status() -> str:
    move = _state.get("gmove")
    if move is None:
        return json.dumps({"phase": "idle"})
    return json.dumps(dict(move.progress.snapshot(), dest=move.dest))


def gdrive_answer(choice: str) -> None:
    """What to do with files that are already in TDrive: "replace", "keep" or "skip"."""
    move = _state.get("gmove")
    if move is not None:
        move.answer(choice)


def gdrive_cancel() -> None:
    move = _state.get("gmove")
    if move is not None:
        move.cancel()


def office_preview(file_id: int) -> str:
    """Word, Excel and PowerPoint files as simple HTML for the in-app viewer."""
    from tdrive.officeview import OFFICE_LIMIT, office_html

    eng = _engine()
    rec = eng.db.get(int(file_id))
    if rec is None or rec.is_dir:
        raise FileNotFoundError("That file no longer exists")
    if rec.size > OFFICE_LIMIT:
        raise ValueError("This document is too large to show here. Use Open with another app.")
    data = _run(eng.read_bytes(rec, 0, rec.size), timeout=300)
    return office_html(rec.name, data)


def download(file_id: int, dest: str) -> int:
    job = _engine().enqueue_download(file_id, dest)
    _state["jobs"][job.id] = job
    return job.id


def upload(path: str, parent_id: int = 1, thumb_path: str = "") -> int:
    job = _engine().enqueue_upload(path, parent_id)
    _state["jobs"][job.id] = job
    with _state["lock"]:
        _state.setdefault("unjournaled", []).append((job, thumb_path))
    return job.id


def mkdir(parent_id: int, name: str) -> int:
    eng = _engine()
    folder = eng.db.mkdir(parent_id, eng.db.unique_name(parent_id, name.strip()))
    with _state["lock"]:
        _state.setdefault("folders", []).append(folder)
    return folder


def mkdirs(path: str) -> int:
    folder = _engine().db.mkdirs(path)
    with _state["lock"]:
        if folder not in _state.setdefault("folders", []):
            _state["folders"].append(folder)
    return folder


def flush_journal() -> int:
    """Announces finished uploads and new folders to the computer and other phones."""
    eng = _engine()
    with _state["lock"]:
        waiting = _state.get("unjournaled", [])
        done = [(j, t) for j, t in waiting if j.finished]
        _state["unjournaled"] = [(j, t) for j, t in waiting if not j.finished]
        folders = _state.get("folders", [])
        _state["folders"] = []
    ids = list(folders)
    for job, thumb in done:
        if job.state == "done" and job.pending_file_id:
            if thumb and os.path.exists(thumb):
                try:
                    with open(thumb, "rb") as f:
                        eng.db.set_thumbnail(job.pending_file_id, f.read())
                except OSError:
                    pass
            ids.append(job.pending_file_id)
        if thumb:
            try:
                os.remove(thumb)
            except OSError:
                pass
    if not ids:
        return 0
    try:
        return _run(eng.send_journal(ids), timeout=120)
    except Exception:
        with _state["lock"]:
            _state["folders"] = ids + _state.get("folders", [])
        raise


def announce_all() -> int:
    """Once per install: announces every file this phone knows, so uploads made by older app versions reach the PC.
    The PC skips files it already has, so repeating this is harmless."""
    eng = _engine()
    flag = eng.base / "announced_all"
    if flag.exists() or eng.demo:
        return 0
    with _state["lock"]:
        if _state.get("announcing"):
            return 0
        _state["announcing"] = True
    try:
        rows = eng.db.conn().execute(
            "SELECT id FROM files WHERE status = 'ready' AND trashed_at IS NULL AND id != 1 ORDER BY id").fetchall()
        ids = [r[0] for r in rows]
        sent = 0
        for start in range(0, len(ids), 200):
            sent += _run(eng.send_journal(ids[start:start + 200]), timeout=180)
        flag.write_text(str(sent))
        log.info("Announced %d existing items to other devices", sent)
        return sent
    finally:
        _state["announcing"] = False


def _start_journal_worker() -> None:
    if _state.get("journal_thread"):
        return

    def loop():
        while True:
            time.sleep(6)
            try:
                if _state["engine"] is not None and _state["engine"].db is not None:
                    announce_all()
                    flush_journal()
            except Exception as e:
                log.warning("Could not announce new files yet: %s", e)

    t = threading.Thread(target=loop, name="tdrive-journal", daemon=True)
    _state["journal_thread"] = t
    t.start()


def backup() -> None:
    """Saves the index to Saved Messages when this phone is the only device; otherwise just announces changes."""
    eng = _engine()
    flush_journal()
    if (eng.base / "phone_primary").exists():
        _run(eng.backup_index(), timeout=120)


def job_status(job_id: int) -> str:
    job = _state["jobs"].get(job_id)
    return json.dumps(job.snapshot() if job else {"state": "missing"})


def cancel(job_id: int) -> None:
    _engine().cancel_job(job_id)


def log_out() -> None:
    """Signs out of Telegram and forgets this phone's copy of the drive, so the next sign-in starts clean."""
    eng = _engine()
    try:
        flush_journal()
    except Exception as e:
        log.warning("Could not announce last uploads before signing out: %s", e)
    try:
        _run(eng.log_out(), timeout=30)
    except Exception as e:
        log.warning("Telegram log out failed: %s", e)
    try:
        if eng.client is not None:
            _run(eng.client.disconnect(), timeout=10)
    except Exception:
        pass
    eng.client = None
    eng.transport = None
    eng.cipher = None
    if eng.db is not None:
        try:
            eng.db.close()
        except Exception:
            pass
    eng.db = None
    with _state["lock"]:
        _state["password"] = None
        _state["sender"] = None
        _state["jobs"] = {}
        _state["unjournaled"] = []
        _state["folders"] = []
        for link in _state["links"].values():
            link.revoked = True
    base = eng.base
    for pattern in ("index*.db", "index*.db-wal", "index*.db-shm", "index.current", "index.db.restored",
                    "vault.json", "vault.json.restored", "announced_all", "phone_primary",
                    "tdrive.session", "tdrive.session-journal"):
        for p in base.glob(pattern):
            try:
                p.unlink()
            except OSError:
                pass


class _Stream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self._serve(head=True)

    def do_GET(self):
        self._serve(head=False)

    def _fail(self, code: int) -> None:
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_html(self, status: int, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(status)
        for k, v in _SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _expired(self) -> None:
        body = ('<div class="card gone"><div class="brand"><b>TDrive</b></div><h1>This link has expired</h1>'
                '<div class="meta">Ask the sender for a new link.</div></div>')
        self._send_html(410, _PAGE.format(title="Link expired", body=body))

    def _lookup_link(self, token: str):
        with _state["lock"]:
            link = _state["links"].get(token)
            return link if link is not None and link.active else None

    def _serve(self, head: bool) -> None:
        from urllib.parse import parse_qs, urlparse
        from tdrive.httprange import parse_range

        eng = _state["engine"]
        parsed = urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        if eng is None or eng.db is None:
            return self._fail(404)
        timer_js = (
            'function fmt(s){if(s<=0)return"This link has expired";'
            'var y=Math.floor(s/31536000),d=Math.floor((s%31536000)/86400),h=Math.floor((s%86400)/3600),m=Math.floor((s%3600)/60),sec=s%60;'
            'if(y>0)return"Link expires in "+y+"y "+d+"d";'
            'if(d>0)return"Link expires in "+d+"d "+h+"h";'
            'if(h>0)return"Link expires in "+h+"h "+m+"m";'
            'return"Link expires in "+m+":"+("0"+sec).slice(-2)}'
            'function tick(){var s=Math.max(0,Math.round((end-Date.now())/1000));'
            'document.getElementById("t").textContent=fmt(s);if(s>0)setTimeout(tick,1000)}tick()</script>'
        )
        qs = parse_qs(parsed.query)
        inline = qs.get("inline") == ["1"]
        attachment = False
        if len(parts) == 2 and parts[0] == "s":
            link = self._lookup_link(parts[1])
            if link is None:
                return self._expired()
            if head:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                return
            prefix = (self.headers.get("x-relay-prefix") or "").rstrip("/")
            s_base = f"{prefix}/s/{quote(link.token)}"
            if link.is_dir:
                qs = parse_qs(parsed.query)
                cur_id = int(qs["folder"][0]) if qs.get("folder") and qs["folder"][0].isdigit() else link.file_id
                cur = eng.db.get(cur_id)
                if cur is None or not cur.is_dir or cur.trashed_at is not None or not any(a.id == link.file_id for a in eng.db.ancestors(cur_id)):
                    return self._expired()
                children = [c for c in eng.db.children(cur_id) if not c.broken]
                from tdrive.sharepage import folder_listing
                s = _state.get("sender") or {}
                sname = s.get("name") or ""
                suname = s.get("username") or ""
                sphoto = s.get("photo")
                if sphoto:
                    b64 = base64.b64encode(sphoto).decode("ascii")
                    brand = f'<img src="data:image/jpeg;base64,{b64}" style="width:28px;height:28px;border-radius:50%;object-fit:cover;vertical-align:middle;margin-right:8px" alt="">'
                else:
                    brand = ""
                brand += f"<b>{escape(sname)}</b>" if sname else "<b>TDrive</b>"
                if suname and suname != sname:
                    brand += f' <span style="color:#8E8E93">({escape(suname)})</span>'
                body = (f'<div class="card" style="width:min(1000px,96vw);text-align:left"><div class="brand">{brand}&nbsp;shared a folder with you</div>'
                        f'{folder_listing(eng.db, link.file_id, cur, children, s_base)}'
                        f'<div class="timer" id="t" style="text-align:center"></div></div>{_PREVIEW_MODAL}<script>var end={int(link.expires_at * 1000)};{timer_js}')
                return self._send_html(200, _PAGE.format(title=escape(cur.name), body=body))
            s = _state.get("sender") or {}
            sname = s.get("name") or ""
            suname = s.get("username") or ""
            sphoto = s.get("photo")
            if sphoto:
                b64 = base64.b64encode(sphoto).decode("ascii")
                brand = f'<img src="data:image/jpeg;base64,{b64}" style="width:28px;height:28px;border-radius:50%;object-fit:cover;vertical-align:middle;margin-right:8px" alt="">'
            else:
                brand = ""
            brand += f"<b>{escape(sname)}</b>" if sname else "<b>TDrive</b>"
            if suname and suname != sname:
                brand += f' <span style="color:#8E8E93">({escape(suname)})</span>'
            dl_url = f"{s_base}/download"
            body = (f'<div class="card"><div class="brand">{brand}&nbsp;shared a file with you</div>'
                    f'<h1>{escape(link.name)}</h1><div class="meta">{_human(link.size)}</div>'
                    f'<div style="display:flex;gap:8px">'
                    f'<a class="zbtn" style="flex:1;text-align:center" href="{dl_url}" onclick="return openPv(this.href,{json.dumps(link.name)})">Preview</a>'
                    f'<a class="btn" style="flex:1" href="{dl_url}">Download</a></div>'
                    f'<div class="timer" id="t"></div></div>{_PREVIEW_MODAL}<script>var end={int(link.expires_at * 1000)};{timer_js}')
            return self._send_html(200, _PAGE.format(title=escape(link.name), body=body))
        if len(parts) == 3 and parts[0] == "s" and parts[2] == "zip":
            link = self._lookup_link(parts[1])
            if link is None or not link.is_dir:
                return self._expired()
            qs = parse_qs(parsed.query)
            cur_id = int(qs["folder"][0]) if qs.get("folder") and qs["folder"][0].isdigit() else link.file_id
            cur = eng.db.get(cur_id)
            if cur is None or not cur.is_dir or cur.trashed_at is not None or not any(a.id == link.file_id for a in eng.db.ancestors(cur_id)):
                return self._expired()
            raw_ids = qs.get("ids", [""])[0]
            chosen = [int(x) for x in raw_ids.split(",") if x.strip().isdigit()] if raw_ids else [cur_id]
            entries = []
            seen = set()

            def walk(r, prefix):
                if r is None or r.trashed_at is not None or r.broken:
                    return
                rel = f"{prefix}/{r.name}" if prefix else r.name
                if r.is_dir:
                    for ch in eng.db.children(r.id):
                        walk(ch, rel)
                elif r.status == "ready" and r.id not in seen:
                    seen.add(r.id)
                    entries.append((rel, r))

            for iid in chosen:
                if not any(a.id == link.file_id for a in eng.db.ancestors(iid)):
                    continue
                r = eng.db.get(iid)
                if r is not None:
                    if r.is_dir and iid == cur_id and not raw_ids:
                        for ch in eng.db.children(r.id):
                            walk(ch, "")
                    else:
                        walk(r, "")
            if not entries:
                return self._fail(404)
            from tdrive.zipstream import zip_pieces, zip_size

            self.close_connection = True
            self.send_response(200)
            for k, v in _SECURITY_HEADERS.items():
                self.send_header(k, v)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(zip_size(entries)))
            self.send_header("Connection", "close")
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(cur.name + '.zip')}")
            self.end_headers()
            if head:
                return
            pieces: queue.Queue = queue.Queue(maxsize=8)
            stop = threading.Event()

            async def pump_zip():
                async def put(item):
                    while not stop.is_set():
                        try:
                            pieces.put_nowait(item)
                            return
                        except queue.Full:
                            await asyncio.sleep(0.05)
                try:
                    async for piece in zip_pieces(eng, entries):
                        if stop.is_set():
                            return
                        await put(piece)
                    await put(None)
                except Exception as e:
                    log.warning("Zip download stopped: %s", e)
                    await put(e)

            eng.submit(pump_zip())
            try:
                while True:
                    item = pieces.get(timeout=300)
                    if item is None or isinstance(item, Exception):
                        break
                    self.wfile.write(item)
            except (BrokenPipeError, ConnectionResetError, queue.Empty, OSError):
                pass
            finally:
                stop.set()
            return
        if len(parts) == 3 and parts[0] == "s" and parts[2] == "download":
            link = self._lookup_link(parts[1])
            if link is None or link.is_dir:
                return self._expired()
            rec = eng.db.get(link.file_id)
            if rec is None or rec.is_dir or rec.status != "ready":
                return self._expired()
            attachment = True
        elif len(parts) == 4 and parts[0] == "s" and parts[2] == "file" and parts[3].isdigit():
            link = self._lookup_link(parts[1])
            if link is None or not link.is_dir:
                return self._expired()
            fid = int(parts[3])
            if not any(a.id == link.file_id for a in eng.db.ancestors(fid)):
                return self._expired()
            rec = eng.db.get(fid)
            if rec is None or rec.is_dir or rec.status != "ready":
                return self._expired()
            attachment = True
        elif len(parts) == 2 and parts[0] == "f" and parts[1].isdigit():
            rec = eng.db.get(int(parts[1]))
            if rec is None or rec.is_dir or rec.status != "ready":
                return self._fail(404)
        else:
            return self._fail(404)
        try:
            rng = parse_range(self.headers.get("Range"), rec.size)
        except ValueError:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{rec.size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if rec.size == 0:
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        start, end = rng if rng else (0, rec.size - 1)
        self.send_response(206 if rng else 200)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Type", rec.mime or "application/octet-stream")
        self.send_header("Content-Length", str(end - start + 1))
        if attachment:
            for k, v in _SECURITY_HEADERS.items():
                self.send_header(k, v)
            disp = "inline" if inline else "attachment"
            self.send_header("Content-Disposition", f"{disp}; filename*=UTF-8''{quote(rec.name)}")
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{rec.size}")
        self.end_headers()
        if head:
            return
        pieces: queue.Queue = queue.Queue(maxsize=6)
        stop = threading.Event()

        async def pump():
            async def put(item):
                while not stop.is_set():
                    try:
                        pieces.put_nowait(item)
                        return
                    except queue.Full:
                        await asyncio.sleep(0.05)
            try:
                from tdrive.categories import category_of
                media = category_of(rec.name) in ("videos", "music")
                reader = eng.stream_range if rng or (media and not attachment) else eng.iter_range
                async for piece in reader(rec, start, end):
                    if stop.is_set():
                        return
                    await put(piece)
                await put(None)
            except Exception as e:
                await put(e)

        eng.submit(pump())
        asked = time.perf_counter()
        first = True
        try:
            while True:
                item = pieces.get(timeout=300)
                if item is None or isinstance(item, Exception):
                    break
                if first:
                    first = False
                    log.info("stream %s bytes=%d- first data after %.2fs", rec.name, start, time.perf_counter() - asked)
                self.wfile.write(item)
        except (BrokenPipeError, ConnectionResetError, queue.Empty, OSError):
            pass
        finally:
            stop.set()


def _start_server() -> None:
    if _state["server"] is not None:
        return
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Stream)
    server.daemon_threads = True
    _state["server"] = server
    _state["port"] = server.server_address[1]
    threading.Thread(target=server.serve_forever, name="tdrive-stream", daemon=True).start()


def _shares_path() -> Optional[Path]:
    eng = _state.get("engine")
    return (eng.base / "shares.json") if eng is not None else None


def _ensure_tunnel_creds() -> tuple[str, str]:
    with _state["lock"]:
        if not _state.get("tunnel_id") or not _state.get("tunnel_secret"):
            _state["tunnel_id"] = secrets.token_hex(8)
            _state["tunnel_secret"] = secrets.token_urlsafe(24)
        return _state["tunnel_id"], _state["tunnel_secret"]


def _load_shares() -> None:
    p = _shares_path()
    if p is None or not p.exists():
        _ensure_tunnel_creds()
        return
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        with _state["lock"]:
            if data.get("tunnel_id") and data.get("tunnel_secret"):
                _state["tunnel_id"] = str(data["tunnel_id"])
                _state["tunnel_secret"] = str(data["tunnel_secret"])
            else:
                _state["tunnel_id"] = secrets.token_hex(8)
                _state["tunnel_secret"] = secrets.token_urlsafe(24)
            if data.get("sender") and _state.get("sender") is None:
                sd = data["sender"]
                _state["sender"] = {
                    "name": sd.get("name") or "",
                    "username": sd.get("username") or "",
                    "photo": base64.b64decode(sd["photo_b64"]) if sd.get("photo_b64") else None,
                }
            now = time.time()
            for item in data.get("links", []):
                link = _ShareLink(
                    token=item["token"],
                    file_id=int(item["file_id"]),
                    name=item["name"],
                    size=int(item["size"]),
                    expires_at=float(item["expires_at"]),
                    is_dir=bool(item.get("is_dir", False)),
                    created_at=float(item.get("created_at", now)),
                    revoked=bool(item.get("revoked", False)),
                    published=bool(item.get("published", False)),
                )
                if link.active:
                    _state["links"][link.token] = link
    except Exception as e:
        log.warning("Failed to load shares.json: %s", e)
        _ensure_tunnel_creds()


def _save_shares() -> None:
    p = _shares_path()
    if p is None:
        return
    try:
        tid, sec = _ensure_tunnel_creds()
        with _state["lock"]:
            links = [
                {
                    "token": l.token,
                    "file_id": l.file_id,
                    "name": l.name,
                    "size": l.size,
                    "expires_at": l.expires_at,
                    "is_dir": l.is_dir,
                    "created_at": l.created_at,
                    "revoked": l.revoked,
                    "published": l.published,
                }
                for l in _state["links"].values()
                if l.active
            ]
        s = _state.get("sender")
        sender_obj = {
            "name": (s or {}).get("name") or "",
            "username": (s or {}).get("username") or "",
            "photo_b64": base64.b64encode(s["photo"]).decode("ascii") if (s or {}).get("photo") else "",
        } if s else None
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"tunnel_id": tid, "tunnel_secret": sec, "sender": sender_obj, "links": links}, indent=2), encoding="utf-8")
        tmp.replace(p)
    except Exception as e:
        log.warning("Failed to save shares.json: %s", e)


def _resume_share_tunnel() -> None:
    try:
        _start_server()
        _wait_tunnel(20)
        eng = _engine()
        if _state.get("sender") is None and not eng.demo:
            try:
                _state["sender"] = _run(eng.account_profile(), timeout=10)
                _save_shares()
            except Exception:
                pass
        with _state["lock"]:
            links = list(_state["links"].values())
        for link in links:
            if link.active and not link.published:
                _publish_share(link)
    except Exception as e:
        log.debug("Background relay resume failed: %s", e)


_CLOUD_CHUNK = 512 * 1024
_CLOUD_MAX_BYTES = 200 * 1024 * 1024


def _build_cloud_meta(link: _ShareLink) -> tuple[dict, list]:
    eng = _engine()
    s = _state.get("sender") or {}
    sender_meta = {
        "name": s.get("name") or "",
        "username": s.get("username") or "",
        "photo_b64": base64.b64encode(s["photo"]).decode("ascii") if s.get("photo") else "",
    }
    nodes: dict[str, dict] = {}
    files_to_upload: list = []
    db = eng.db
    if link.is_dir:
        def walk(fid: int) -> None:
            rec = db.get(fid)
            if rec is None or rec.trashed_at is not None or rec.broken:
                return
            if rec.is_dir:
                kids = [c for c in db.children(fid) if not c.broken and c.trashed_at is None]
                nodes[str(rec.id)] = {
                    "id": rec.id, "name": rec.name, "is_dir": True,
                    "parent_id": rec.parent_id, "size": 0, "children": [c.id for c in kids],
                }
                for c in kids:
                    walk(c.id)
            else:
                nodes[str(rec.id)] = {
                    "id": rec.id, "name": rec.name, "is_dir": False,
                    "parent_id": rec.parent_id, "size": rec.size,
                }
                files_to_upload.append(rec)
        walk(link.file_id)
    else:
        rec = db.get(link.file_id)
        if rec is not None:
            files_to_upload.append(rec)
    meta = {
        "token": link.token,
        "expires_at": link.expires_at,
        "is_dir": link.is_dir,
        "file_id": link.file_id,
        "name": link.name,
        "size": link.size,
        "sender": sender_meta,
        "nodes": nodes,
    }
    return meta, files_to_upload


def _set_share_progress(done: int, total: int, label: str) -> None:
    _state["share_progress"] = {"done": int(done), "total": int(total), "label": label}


def share_progress() -> str:
    p = _state.get("share_progress") or {"done": 0, "total": 0, "label": "Connecting to cloud relay..."}
    return json.dumps(p)


def _publish_share(link: _ShareLink) -> None:
    from tdrive.relay import RelaySession

    sess = RelaySession(_relay(), timeout=45)
    try:
        eng = _engine()
        meta, files = _build_cloud_meta(link)
        total_bytes = sum(max(0, int(r.size)) for r in files)
        if total_bytes > _CLOUD_MAX_BYTES:
            return
        tid, sec = _ensure_tunnel_creds()
        tid_q, sec_q, tok_q = quote(tid), quote(sec), quote(link.token)
        _set_share_progress(0, total_bytes, f"Uploading {link.name} to cloud ({_human(total_bytes)})...")

        async def _upload_all() -> bool:
            sent_bytes = 0
            for rec in files:
                if link.revoked or not link.active:
                    return False
                if rec.size <= 0:
                    continue
                idx = 0
                buf = bytearray()
                async for ch in eng.iter_range(rec, 0, rec.size - 1):
                    buf.extend(ch)
                    while len(buf) >= _CLOUD_CHUNK:
                        part = bytes(buf[:_CLOUD_CHUNK])
                        del buf[:_CLOUD_CHUNK]
                        code, _ = await asyncio.to_thread(
                            sess.request, "PUT",
                            f"/_publish/{tid_q}/chunk?secret={sec_q}&token={tok_q}&file_id={rec.id}&idx={idx}",
                            part,
                        )
                        if code >= 400:
                            return False
                        sent_bytes += len(part)
                        _set_share_progress(sent_bytes, total_bytes, f"Uploading {rec.name} ({_human(sent_bytes)} / {_human(total_bytes)})...")
                        idx += 1
                if buf:
                    part = bytes(buf)
                    code, _ = await asyncio.to_thread(
                        sess.request, "PUT",
                        f"/_publish/{tid_q}/chunk?secret={sec_q}&token={tok_q}&file_id={rec.id}&idx={idx}",
                        part,
                    )
                    if code >= 400:
                        return False
                    sent_bytes += len(part)
                    _set_share_progress(sent_bytes, total_bytes, f"Uploading {rec.name} ({_human(sent_bytes)} / {_human(total_bytes)})...")
            return True

        if not _run(_upload_all(), timeout=600):
            return
        _set_share_progress(total_bytes, total_bytes, "Finalizing cloud link...")
        code, _ = sess.request(
            "POST",
            f"/_publish/{tid_q}/meta?secret={sec_q}",
            json.dumps(meta).encode("utf-8"),
            content_type="application/json",
        )
        if code < 400:
            with _state["lock"]:
                if link.token in _state["links"]:
                    _state["links"][link.token].published = True
            _save_shares()
    except Exception as e:
        log.warning("Cloud publish failed for %s: %s", link.token, e)
    finally:
        sess.close()


def _publish_meta_only(link: _ShareLink) -> None:
    from tdrive.relay import relay_request

    try:
        tid, sec = _ensure_tunnel_creds()
        meta, _ = _build_cloud_meta(link)
        relay_request(
            _relay(),
            "POST",
            f"/_publish/{quote(tid)}/meta?secret={quote(sec)}",
            json.dumps(meta).encode("utf-8"),
            content_type="application/json",
        )
    except Exception as e:
        log.debug("Cloud meta update failed for %s: %s", link.token, e)


def _revoke_cloud(token: str) -> None:
    from tdrive.relay import relay_request

    try:
        tid, sec = _ensure_tunnel_creds()
        relay_request(
            _relay(),
            "POST",
            f"/_revoke/{quote(tid)}?secret={quote(sec)}&token={quote(token)}",
        )
    except Exception as e:
        log.debug("Cloud revoke failed for %s: %s", token, e)


def _relay():
    from tdrive.relay import NEED_RELAY, parse_relay

    s = _engine().settings
    relay = parse_relay(s.relay_url, s.relay_key, s.relay_proxy)
    if relay is None:
        raise OSError(NEED_RELAY)
    return relay


def _share_base() -> str:
    try:
        return f"{_relay().url}/t/{_ensure_tunnel_creds()[0]}"
    except (OSError, ValueError):
        return ""


def _live_tunnel():
    """The running connection to the relay, started when needed. Call with the state lock free."""
    from tdrive.relay import RelayClient

    relay = _relay()
    tid, sec = _ensure_tunnel_creds()
    with _state["lock"]:
        tunnel = _state["tunnel"]
        if tunnel is None or tunnel.relay != relay:
            if tunnel is not None:
                tunnel.close()
            tunnel = _state["tunnel"] = RelayClient(relay, _state["port"], tid, sec)
    return tunnel


def _wait_tunnel(timeout: float) -> str:
    from tdrive.relay import BLOCKED

    tunnel = _live_tunnel()
    if not tunnel.connected.wait(timeout):
        log.warning("Relay failed: %s", tunnel.last_error)
        raise OSError(BLOCKED)
    return _share_base()


def relay_settings() -> str:
    s = _engine().settings
    return json.dumps({"address": s.relay_url, "key": s.relay_key, "proxy": s.relay_proxy})


def set_relay(address: str, key: str, proxy: str = "") -> None:
    """Checks and saves the user's share relay. An empty address turns sharing off."""
    from tdrive.relay import parse_relay

    eng = _engine()
    relay = parse_relay(address, key, proxy)
    if relay is not None:
        relay.check()
    s = eng.settings
    changed = (relay.url if relay else "") != s.relay_url
    s.relay_url, s.relay_key, s.relay_proxy = (relay.url if relay else ""), key.strip(), proxy.strip()
    s.save(eng.base)
    with _state["lock"]:
        tunnel, _state["tunnel"] = _state["tunnel"], None
        if changed:
            for link in _state["links"].values():
                link.published = False
        waiting = bool(_state["links"])
    if tunnel is not None:
        tunnel.close()
    _save_shares()
    if waiting and relay is not None:
        threading.Thread(target=_resume_share_tunnel, name="tdrive-share-resume", daemon=True).start()


def share_link(file_id: int, minutes: float = 5) -> str:
    eng = _engine()
    rec = eng.db.get(file_id)
    if rec is None:
        raise ValueError("Item not found")
    _set_share_progress(0, 0, "Connecting to cloud relay...")
    _start_server()
    _save_shares()
    base = _wait_tunnel(35)
    if _state.get("sender") is None and not eng.demo:
        try:
            _state["sender"] = _run(eng.account_profile(), timeout=10)
        except Exception:
            pass
    link = _ShareLink(secrets.token_urlsafe(18), file_id, rec.name, rec.size,
                      time.time() + float(minutes) * 60, is_dir=rec.is_dir)
    with _state["lock"]:
        _state["links"] = {t: l for t, l in _state["links"].items() if l.active}
        _state["links"][link.token] = link
    _save_shares()
    _publish_share(link)
    return json.dumps({"token": link.token, "url": f"{base}/s/{link.token}", "expires_at": link.expires_at})


def set_share_duration(token: str, minutes: float) -> str:
    with _state["lock"]:
        link = _state["links"].get(token)
        if link is None or link.revoked:
            raise ValueError("Link is no longer active")
        link.expires_at = time.time() + float(minutes) * 60
        out = json.dumps({"token": link.token, "expires_at": link.expires_at})
    _save_shares()
    if link.published:
        threading.Thread(target=_publish_meta_only, args=(link,), daemon=True).start()
    return out


def extend_share(token: str, minutes: float = 5) -> str:
    with _state["lock"]:
        link = _state["links"].get(token)
        if link is None or link.revoked:
            raise ValueError("Link is no longer active")
        link.expires_at = max(link.expires_at, time.time()) + minutes * 60
        out = json.dumps({"token": link.token, "expires_at": link.expires_at})
    _save_shares()
    if link.published:
        threading.Thread(target=_publish_meta_only, args=(link,), daemon=True).start()
    return out


def revoke_share(token: str) -> None:
    with _state["lock"]:
        link = _state["links"].get(token)
        if link is not None:
            link.revoked = True
    _save_shares()
    threading.Thread(target=_revoke_cloud, args=(token,), daemon=True).start()


def active_shares() -> str:
    base = _share_base()
    with _state["lock"]:
        _state["links"] = {t: l for t, l in _state["links"].items() if l.active}
        items = [
            {"token": l.token, "name": l.name, "dir": l.is_dir,
             "url": f"{base}/s/{l.token}" if base else "", "expires_at": l.expires_at}
            for l in _state["links"].values()
        ]
    return json.dumps({"items": items})

def _timed(name, fn, *args):
    started = time.perf_counter()
    try:
        return fn(*args)
    finally:
        log.info("%s took %.2fs", name, time.perf_counter() - started)


def diagnostics() -> str:
    """Speed-related facts the app shows on the profile sheet."""
    telethon_fast = False
    try:
        from telethon.crypto import libssl

        telethon_fast = libssl.encrypt_ige is not None
    except Exception:
        pass
    try:
        import cryptg  # noqa: F401
        telethon_fast = True
    except ImportError:
        pass
    return json.dumps({
        "fast_encryption": telethon_fast,
        "openssl": os.path.basename(_state.get("openssl") or "") or None,
        "python": sys.version.split()[0],
    })


def unlock(*args):
    return _timed("unlock", _unlock_impl, *args)


def refresh(*args):
    return _timed("refresh", _refresh_impl, *args)


def list_folder(*args):
    return _timed("list_folder", _list_folder_impl, *args)


def list_section(*args):
    return _timed("list_section", _list_section_impl, *args)


def search(*args):
    return _timed("search", _search_impl, *args)

"""Public download links, served from this computer through a persistent Cloudflare WebSocket relay."""

import base64
import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import quote
from xml.sax.saxutils import escape

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse

from .engine import Engine
from .relay import BLOCKED, NEED_RELAY, RelayClient, RelaySession, parse_relay, relay_request
from .sharepage import folder_listing
from .zipstream import zip_pieces, zip_size
from .webdav import _etag, _http_date, _Server, parse_range

log = logging.getLogger("tdrive.share")

_SECURITY_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex",
                     "X-Content-Type-Options": "nosniff"}


_CLOUD_CHUNK = 512 * 1024
_CLOUD_MAX_BYTES = 200 * 1024 * 1024


@dataclass
class ShareLink:
    token: str
    file_id: int
    name: str
    size: int
    expires_at: float
    is_dir: bool = False
    created_at: float = field(default_factory=time.time)
    downloads: int = 0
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
background:#1E1E1E;color:#fff;font-family:"Segoe UI Variable Text","Segoe UI",-apple-system,"SF Pro Text",Inter,sans-serif}}
.card{{width:min(440px,92vw);background:#252527;border:1px solid #323235;border-radius:20px;padding:36px 32px;
text-align:center;box-shadow:0 24px 60px rgba(0,0,0,.45)}}.brand{{display:flex;align-items:center;justify-content:center;
gap:8px;color:#A1A1A6;font-size:14px;margin-bottom:26px}}.brand b{{color:#fff}}.icon{{width:76px;height:88px;margin:0 auto 18px}}
h1{{font-size:19px;font-weight:600;margin:0 0 6px;word-break:break-word}}.meta{{color:#A1A1A6;font-size:14px;margin-bottom:26px}}
.btn{{display:block;background:#0A84FF;color:#fff;text-decoration:none;font-weight:600;font-size:15px;padding:14px;
border-radius:12px}}a.btn:hover{{background:#409CFF}}.timer{{margin-top:16px;color:#A1A1A6;font-size:13px}}
.gone h1{{color:#FF453A}}.note{{margin-top:22px;color:#6E6E73;font-size:12px}}
.list{{text-align:left;margin:18px 0 8px;max-height:52vh;overflow:auto;border-top:1px solid #323235}}
.row{{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 12px 10px 4px;border-bottom:1px solid #2F2F33;min-width:max-content}}
.row a{{color:#fff;text-decoration:none;font-size:14px;white-space:nowrap;flex:1}}.row a:hover{{color:#409CFF}}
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

_LOGO = ('<svg width="22" height="22" viewBox="0 0 64 64"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
         '<stop offset="0" stop-color="#2D8CFF"/><stop offset=".55" stop-color="#3F6BFF"/>'
         '<stop offset="1" stop-color="#7A4DFF"/></linearGradient></defs>'
         '<rect x="2" y="2" width="60" height="60" rx="15" fill="url(#g)"/><g fill="#fff">'
         '<circle cx="22.5" cy="36.5" r="9.5"/><circle cx="33.5" cy="28.5" r="13"/><circle cx="44.5" cy="36.5" r="8.5"/>'
         '<rect x="13" y="34" width="40" height="12" rx="6"/></g>'
         '<path d="M29.6 35.4v-2.3a3.9 4.7 0 0 1 7.8 0v2.3" fill="none" stroke="#4558FF" stroke-width="2.3"/>'
         '<rect x="27.4" y="34.6" width="12.2" height="9.2" rx="2.2" fill="#4558FF"/></svg>')
_FILE_ICON = ('<svg class="icon" viewBox="0 0 64 74"><path d="M8 4h32l18 18v44a4 4 0 0 1-4 4H8a4 4 0 0 1-4-4V8a4 4 0 0 1 '
              '4-4z" fill="#F2F2F4"/><path d="M40 4v14a4 4 0 0 0 4 4h14z" fill="#B9B9BF"/><rect x="4" y="42" width="40" '
              'height="18" rx="4" fill="#0A84FF"/><text x="24" y="55" font-size="11" font-weight="700" fill="#fff" '
              'text-anchor="middle" font-family="Segoe UI,Arial">{ext}</text></svg>')


_TIMER_JS = ('function fmt(s){if(s<=0)return"This link has expired";'
             'var y=Math.floor(s/31536000),d=Math.floor((s%31536000)/86400),h=Math.floor((s%86400)/3600),m=Math.floor((s%3600)/60),sec=s%60;'
             'if(y>0)return"Link expires in "+y+"y "+d+"d";'
             'if(d>0)return"Link expires in "+d+"d "+h+"h";'
             'if(h>0)return"Link expires in "+h+"h "+m+"m";'
             'return"Link expires in "+m+":"+("0"+sec).slice(-2)}'
             'function tick(){var s=Math.max(0,Math.round((end-Date.now())/1000));'
             'document.getElementById("t").textContent=fmt(s);if(s>0)setTimeout(tick,1000)}tick()</script>')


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


def _in_subtree(db, root_id: int, target_id: int) -> bool:
    return any(a.id == root_id for a in db.ancestors(target_id))


def _collect_zip_entries(db, root_id: int, item_ids: list[int]) -> list[tuple[str, object]]:
    entries: list[tuple[str, object]] = []
    seen: set[int] = set()

    def walk(rec, prefix: str) -> None:
        if rec is None or rec.trashed_at is not None or rec.broken:
            return
        rel = f"{prefix}/{rec.name}" if prefix else rec.name
        if rec.is_dir:
            for ch in db.children(rec.id):
                walk(ch, rel)
        elif rec.status == "ready" and rec.id not in seen:
            seen.add(rec.id)
            entries.append((rel, rec))

    for iid in item_ids:
        if not _in_subtree(db, root_id, iid):
            continue
        rec = db.get(iid)
        if rec is not None:
            if rec.is_dir and iid == root_id:
                for ch in db.children(rec.id):
                    walk(ch, "")
            else:
                walk(rec, "")
    return entries


def create_share_app(service: "ShareService") -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def sender_brand() -> str:
        s = getattr(service, "sender", None) or {}
        name = s.get("name") or ""
        uname = s.get("username") or ""
        photo = s.get("photo")
        if photo:
            b64 = base64.b64encode(photo).decode("ascii")
            avatar = f'<img src="data:image/jpeg;base64,{b64}" style="width:28px;height:28px;border-radius:50%;object-fit:cover" alt="">'
        else:
            avatar = _LOGO
        label = f"<b>{escape(name)}</b>" if name else "<b>TDrive</b>"
        if uname and uname != name:
            label += f' <span style="color:#8E8E93">({escape(uname)})</span>'
        return f"{avatar}{label}"
    def expired_page() -> HTMLResponse:
        body = (f'<div class="card gone"><div class="brand">{_LOGO}<b>TDrive</b></div><h1>This link has expired</h1>'
                '<div class="meta">Ask the sender for a new link.</div></div>')
        return HTMLResponse(_PAGE.format(title="Link expired", body=body), status_code=410,
                            headers=_SECURITY_HEADERS)

    def stream_record(request: Request, rec, token: str):
        if rec is None or rec.is_dir or rec.status != "ready" or rec.trashed_at is not None or rec.broken:
            return expired_page()
        inline = request.query_params.get("inline") == "1"
        disp = "inline" if inline else "attachment"
        headers = dict(_SECURITY_HEADERS)
        headers.update({"Accept-Ranges": "bytes", "ETag": _etag(rec), "Last-Modified": _http_date(rec.modified_at),
                        "Content-Disposition": f"{disp}; filename*=UTF-8''{quote(rec.name)}"})
        media = rec.mime or "application/octet-stream"
        try:
            rng = parse_range(request.headers.get("range"), rec.size)
        except ValueError:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{rec.size}"})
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
            service.count_download(token)
        reader = service.engine.stream_range if rng else service.engine.iter_range
        return StreamingResponse(reader(rec, start, end), status_code=status, headers=headers, media_type=media)

    @app.get("/s/{token}")
    async def landing(token: str, request: Request, folder: Optional[int] = None):
        link = service.lookup(token)
        if link is None:
            return expired_page()
        prefix = request.headers.get("x-relay-prefix", "").rstrip("/")
        s_base = f"{prefix}/s/{quote(token)}"
        if link.is_dir:
            db = service.engine.db
            cur_id = folder if folder is not None else link.file_id
            cur = db.get(cur_id)
            if cur is None or not cur.is_dir or cur.trashed_at is not None or not _in_subtree(db, link.file_id, cur_id):
                return expired_page()
            children = [c for c in db.children(cur_id) if not c.broken]
            body = (f'<div class="card" style="width:min(1000px,96vw);text-align:left"><div class="brand" style="justify-content:flex-start">'
                    f'{sender_brand()}&nbsp;shared a folder with you</div>'
                    f'{folder_listing(db, link.file_id, cur, children, s_base)}'
                    f'<div class="timer" id="t" style="text-align:center"></div></div>{_PREVIEW_MODAL}<script>var end={int(link.expires_at * 1000)};'
                    f'{_TIMER_JS}')
            return HTMLResponse(_PAGE.format(title=escape(cur.name), body=body), headers=_SECURITY_HEADERS)
        ext = escape((link.name.rsplit(".", 1)[-1] if "." in link.name else "FILE")[:4].upper())
        dl_url = f"{s_base}/download"
        body = (f'<div class="card"><div class="brand">{sender_brand()}&nbsp;shared a file with you</div>'
                f'{_FILE_ICON.format(ext=ext)}<h1>{escape(link.name)}</h1><div class="meta">{_human(link.size)}</div>'
                f'<div style="display:flex;gap:8px">'
                f'<a class="zbtn" style="flex:1;text-align:center" href="{dl_url}" onclick="return openPv(this.href,{json.dumps(link.name)})">Preview</a>'
                f'<a class="btn" style="flex:1" href="{dl_url}">Download</a></div>'
                f'<div class="timer" id="t"></div></div>{_PREVIEW_MODAL}<script>var end={int(link.expires_at * 1000)};'
                f'{_TIMER_JS}')
        return HTMLResponse(_PAGE.format(title=escape(link.name), body=body), headers=_SECURITY_HEADERS)

    @app.api_route("/s/{token}/download", methods=["GET", "HEAD"])
    async def download(token: str, request: Request):
        link = service.lookup(token)
        if link is None or link.is_dir:
            return expired_page()
        return stream_record(request, service.engine.db.get(link.file_id), token)

    @app.api_route("/s/{token}/file/{item_id}", methods=["GET", "HEAD"])
    async def download_in_folder(token: str, item_id: int, request: Request):
        link = service.lookup(token)
        if link is None or not link.is_dir:
            return expired_page()
        db = service.engine.db
        if not _in_subtree(db, link.file_id, item_id):
            return expired_page()
        return stream_record(request, db.get(item_id), token)

    @app.get("/s/{token}/zip")
    async def download_zip(token: str, folder: Optional[int] = None, ids: Optional[str] = None):
        link = service.lookup(token)
        if link is None or not link.is_dir:
            return expired_page()
        db = service.engine.db
        cur_id = folder if folder is not None else link.file_id
        cur = db.get(cur_id)
        if cur is None or not cur.is_dir or cur.trashed_at is not None or not _in_subtree(db, link.file_id, cur_id):
            return expired_page()
        if ids:
            chosen = [int(x) for x in ids.split(",") if x.strip().isdigit()]
        else:
            chosen = [cur_id]
        entries = _collect_zip_entries(db, link.file_id, chosen)
        if not entries:
            return Response(status_code=404)
        service.count_download(token)
        headers = dict(_SECURITY_HEADERS)
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(cur.name + '.zip')}"
        headers["Content-Length"] = str(zip_size(entries))
        return StreamingResponse(zip_pieces(service.engine, entries), media_type="application/zip", headers=headers)

    return app


class ShareService:
    """Owns the share server, the persistent Cloudflare WebSocket relay and the table of live links."""

    def __init__(self, engine: Engine, port: int = 8091):
        self.engine = engine
        self.port = port
        self.links: dict[str, ShareLink] = {}
        self.sender: Optional[dict] = None
        self.lock = threading.Lock()
        self.public_url: Optional[str] = None
        self._server: Optional[_Server] = None
        self._server_thread: Optional[threading.Thread] = None
        self._relay: Optional[RelayClient] = None
        self._start_lock = threading.Lock()
        self._store_path = self.engine.base / "shares.json"
        self._tunnel_id = secrets.token_hex(8)
        self._tunnel_secret = secrets.token_urlsafe(24)
        s = self.engine.settings
        try:
            self.relay = parse_relay(s.relay_url, s.relay_key, s.relay_proxy)
        except ValueError as e:
            log.warning("Ignoring the saved share relay: %s", e)
            self.relay = None
        self._published_to = ""
        self._load_state()
        self._resume()

    @property
    def can_share(self) -> bool:
        return self.relay is not None or self.engine.demo

    def set_relay(self, address: str, key: str, proxy: str = "") -> None:
        """Switches to another relay. Live links move to it and get a new address."""
        relay = parse_relay(address, key, proxy)
        s = self.engine.settings
        s.relay_url, s.relay_key, s.relay_proxy = (relay.url if relay else ""), key.strip(), proxy.strip()
        if relay == self.relay:
            return
        self.stop_tunnel()
        self.relay = relay
        self._forget_other_relay()
        self._resume()

    def _forget_other_relay(self) -> None:
        if self.relay is not None and self._published_to != self.relay.url:
            self._published_to = self.relay.url
            for link in self.links.values():
                link.published = False

    def _resume(self) -> None:
        if self.links and self.relay is not None and not self.engine.demo:
            self.public_url = self._base()
            threading.Thread(target=self._resume_quietly, name="tdrive-share-resume", daemon=True).start()

    def _base(self) -> str:
        return f"{self.relay.url}/t/{self._tunnel_id}" if self.relay is not None else ""

    def _on_relay(self) -> bool:
        return self.relay is not None and (not self.public_url or self.public_url.startswith(self.relay.url))

    def _resume_quietly(self) -> None:
        try:
            self.ensure_ready(timeout=20)
            if self.sender is None and not self.engine.demo:
                try:
                    self.sender = self.engine.run_sync(self.engine.account_profile(), timeout=10)
                    self._save_state()
                except Exception:
                    pass
            for link in list(self.links.values()):
                if link.active and not link.published:
                    self._publish_share(link)
        except Exception as exc:
            log.debug("Background relay resume failed: %s", exc)

    def _build_cloud_meta(self, link: ShareLink) -> tuple[dict, list]:
        s = self.sender or {}
        sender_meta = {
            "name": s.get("name") or "",
            "username": s.get("username") or "",
            "photo_b64": base64.b64encode(s["photo"]).decode("ascii") if s.get("photo") else "",
        }
        nodes: dict[str, dict] = {}
        files_to_upload: list = []
        db = self.engine.db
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

    def _publish_share(self, link: ShareLink, on_progress=None) -> None:
        if not self._on_relay():
            return
        sess = RelaySession(self.relay, timeout=45)
        try:
            meta, files = self._build_cloud_meta(link)
            total_bytes = sum(max(0, int(r.size)) for r in files)
            if total_bytes > _CLOUD_MAX_BYTES:
                log.info("Share %s exceeds cloud cache limit (%d bytes), staying relay-only", link.token, total_bytes)
                return
            sec_q = quote(self._tunnel_secret)
            tid_q = quote(self._tunnel_id)
            tok_q = quote(link.token)
            if on_progress is not None:
                on_progress(0, total_bytes, f"Uploading {link.name} to cloud ({_human(total_bytes)})...")

            async def _upload_all() -> bool:
                import asyncio
                sent_bytes = 0
                for rec in files:
                    if link.revoked or not link.active:
                        return False
                    if rec.size <= 0:
                        continue
                    idx = 0
                    buf = bytearray()
                    async for ch in self.engine.iter_range(rec, 0, rec.size - 1):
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
                                log.warning("Cloud chunk upload failed (%s) for %s", code, link.token)
                                return False
                            sent_bytes += len(part)
                            if on_progress is not None:
                                on_progress(sent_bytes, total_bytes, f"Uploading {rec.name} ({_human(sent_bytes)} / {_human(total_bytes)})...")
                            idx += 1
                    if buf:
                        part = bytes(buf)
                        code, _ = await asyncio.to_thread(
                            sess.request, "PUT",
                            f"/_publish/{tid_q}/chunk?secret={sec_q}&token={tok_q}&file_id={rec.id}&idx={idx}",
                            part,
                        )
                        if code >= 400:
                            log.warning("Cloud chunk upload failed (%s) for %s", code, link.token)
                            return False
                        sent_bytes += len(part)
                        if on_progress is not None:
                            on_progress(sent_bytes, total_bytes, f"Uploading {rec.name} ({_human(sent_bytes)} / {_human(total_bytes)})...")
                return True

            ok = self.engine.run_sync(_upload_all(), timeout=600)
            if not ok:
                return
            if on_progress is not None:
                on_progress(total_bytes, total_bytes, "Finalizing cloud link...")
            code, _ = sess.request(
                "POST",
                f"/_publish/{tid_q}/meta?secret={sec_q}",
                json.dumps(meta).encode("utf-8"),
                content_type="application/json",
            )
            if code < 400:
                with self.lock:
                    if link.token in self.links:
                        self.links[link.token].published = True
                self._save_state()
                log.info("Published share %s to Cloudflare Store (%d bytes)", link.token, total_bytes)
            else:
                log.warning("Cloud meta publish failed (%s) for %s", code, link.token)
        except Exception as exc:
            log.warning("Cloud publish failed for %s: %s", link.token, exc)
        finally:
            sess.close()

    def _publish_meta_only(self, link: ShareLink) -> None:
        if not self._on_relay():
            return
        try:
            meta, _ = self._build_cloud_meta(link)
            relay_request(
                self.relay,
                "POST",
                f"/_publish/{quote(self._tunnel_id)}/meta?secret={quote(self._tunnel_secret)}",
                json.dumps(meta).encode("utf-8"),
                content_type="application/json",
            )
        except Exception as exc:
            log.debug("Cloud meta update failed for %s: %s", link.token, exc)

    def _revoke_cloud(self, token: str) -> None:
        if not self._on_relay():
            return
        try:
            relay_request(
                self.relay,
                "POST",
                f"/_revoke/{quote(self._tunnel_id)}?secret={quote(self._tunnel_secret)}&token={quote(token)}",
            )
        except Exception as exc:
            log.debug("Cloud revoke failed for %s: %s", token, exc)

    def _load_state(self) -> None:
        try:
            if not self._store_path.exists():
                return
            data = json.loads(self._store_path.read_text(encoding="utf-8"))
            if data.get("tunnel_id") and data.get("tunnel_secret"):
                self._tunnel_id = str(data["tunnel_id"])
                self._tunnel_secret = str(data["tunnel_secret"])
            if data.get("sender") and self.sender is None:
                sd = data["sender"]
                self.sender = {
                    "name": sd.get("name") or "",
                    "username": sd.get("username") or "",
                    "photo": base64.b64decode(sd["photo_b64"]) if sd.get("photo_b64") else None,
                }
            now = time.time()
            for item in data.get("links", []):
                link = ShareLink(
                    token=item["token"],
                    file_id=int(item["file_id"]),
                    name=item["name"],
                    size=int(item["size"]),
                    expires_at=float(item["expires_at"]),
                    is_dir=bool(item.get("is_dir", False)),
                    created_at=float(item.get("created_at", now)),
                    downloads=int(item.get("downloads", 0)),
                    revoked=bool(item.get("revoked", False)),
                    published=bool(item.get("published", False)),
                )
                if link.active:
                    self.links[link.token] = link
            self._published_to = str(data.get("relay") or "")
            self._forget_other_relay()
        except Exception as exc:
            log.debug("Failed to load shares.json: %s", exc)

    def _save_state(self) -> None:
        try:
            self._store_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "relay": self._published_to,
                "tunnel_id": self._tunnel_id,
                "tunnel_secret": self._tunnel_secret,
                "sender": {
                    "name": (self.sender or {}).get("name") or "",
                    "username": (self.sender or {}).get("username") or "",
                    "photo_b64": base64.b64encode(self.sender["photo"]).decode("ascii") if (self.sender or {}).get("photo") else "",
                } if self.sender else None,
                "links": [
                    {
                        "token": l.token,
                        "file_id": l.file_id,
                        "name": l.name,
                        "size": l.size,
                        "expires_at": l.expires_at,
                        "is_dir": l.is_dir,
                        "created_at": l.created_at,
                        "downloads": l.downloads,
                        "revoked": l.revoked,
                        "published": l.published,
                    }
                    for l in self.links.values()
                    if l.active
                ],
            }
            tmp = self._store_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self._store_path)
        except Exception as exc:
            log.debug("Failed to save shares.json: %s", exc)

    def lookup(self, token: str) -> Optional[ShareLink]:
        with self.lock:
            link = self.links.get(token)
            return link if link is not None and link.active else None

    def count_download(self, token: str) -> None:
        with self.lock:
            if token in self.links:
                self.links[token].downloads += 1
        self._save_state()

    def _start_server(self) -> None:
        if self._server_thread and self._server_thread.is_alive():
            return
        import uvicorn

        config = uvicorn.Config(create_share_app(self), host="127.0.0.1", port=self.port, log_level="warning",
                                lifespan="off", loop="asyncio", http="h11", access_log=False)
        self._server = _Server(config)
        self._server_thread = threading.Thread(target=self._server.run, name="tdrive-share", daemon=True)
        self._server_thread.start()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not self._server.started and self._server_thread.is_alive():
            time.sleep(0.05)
        if not self._server.started:
            raise OSError(f"Could not start the share server on port {self.port}")

    def _start_tunnel(self, timeout: float) -> str:
        if self.relay is None:
            raise OSError(NEED_RELAY)
        self._published_to = self.relay.url
        url = self._base()
        if self._relay is not None and self._relay.connected.is_set():
            self.public_url = url
            return url
        if self._relay is not None:
            self._relay.close()
        self._save_state()
        relay = RelayClient(self.relay, self.port, self._tunnel_id, self._tunnel_secret)
        self._relay = relay
        if not relay.connected.wait(timeout):
            detail = relay.last_error
            self.stop_tunnel()
            log.warning("Relay failed: %s", detail)
            raise OSError(BLOCKED)
        self.public_url = url
        return url

    def ensure_ready(self, timeout: float = 45) -> str:
        with self._start_lock:
            self._start_server()
            url = self._start_tunnel(timeout)
            self.public_url = url
            return url

    def create(self, file_id: int, minutes: float = 5, on_progress=None) -> tuple[ShareLink, str]:
        """Blocking: may start the server, tunnel, and publish to cloud. Call it off the UI thread."""
        rec = self.engine.db.get(file_id)
        if rec is None:
            raise ValueError("Item not found")
        if on_progress is not None:
            on_progress(0, 0, "Connecting to cloud relay...")
        base = self.ensure_ready()
        if self.sender is None and not self.engine.demo:
            try:
                self.sender = self.engine.run_sync(self.engine.account_profile(), timeout=10)
            except Exception:
                pass
        link = ShareLink(secrets.token_urlsafe(18), file_id, rec.name, rec.size,
                         time.time() + minutes * 60, is_dir=rec.is_dir)
        with self.lock:
            self.links = {t: l for t, l in self.links.items() if l.active}
            self.links[link.token] = link
        self._save_state()
        self._publish_share(link, on_progress=on_progress)
        return link, f"{base}/s/{link.token}"

    def set_duration(self, token: str, minutes: float) -> Optional[ShareLink]:
        with self.lock:
            link = self.links.get(token)
            if link is not None and not link.revoked:
                link.expires_at = time.time() + minutes * 60
        def _sync():
            self._save_state()
            if link is not None and link.published:
                self._publish_meta_only(link)
        threading.Thread(target=_sync, daemon=True).start()
        return link

    def extend(self, token: str, minutes: float = 5) -> Optional[ShareLink]:
        with self.lock:
            link = self.links.get(token)
            if link is not None and not link.revoked:
                link.expires_at = max(link.expires_at, time.time()) + minutes * 60
        def _sync():
            self._save_state()
            if link is not None and link.published:
                self._publish_meta_only(link)
        threading.Thread(target=_sync, daemon=True).start()
        return link

    def revoke(self, token: str) -> None:
        with self.lock:
            if token in self.links:
                self.links[token].revoked = True
        def _sync():
            self._save_state()
            self._revoke_cloud(token)
        threading.Thread(target=_sync, daemon=True).start()

    def active_links(self) -> list[tuple[ShareLink, str]]:
        base = self.public_url or self._base()
        with self.lock:
            self.links = {t: l for t, l in self.links.items() if l.active}
            return [(l, f"{base}/s/{l.token}" if base else "") for l in self.links.values()]

    def stop_tunnel(self) -> None:
        if self._relay is not None:
            self._relay.close()
            self._relay = None
        self.public_url = None

    def stop(self) -> None:
        self.stop_tunnel()
        if self._server is not None:
            self._server.should_exit = True
        if self._server_thread is not None:
            self._server_thread.join(timeout=5)
        self._server = None
        self._server_thread = None

"""The browsable page behind a shared-folder link: a path bar, folders as tiles, then files. Used on the PC and the phone."""
import re
from html import escape

_FOLDER_SVG = ('<svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true"><path fill="#8AB4F8" '
               'd="M10 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-8l-2-2z"/></svg>')
_SHARED_SVG = ('<svg viewBox="0 0 24 24" width="26" height="26" aria-hidden="true"><path fill="#8AB4F8" '
               'd="M10 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-8l-2-2z"/>'
               '<circle cx="12" cy="12" r="2.2" fill="#1E1E1E"/><path d="M8.2 17a3.8 3.8 0 0 1 7.6 0z" fill="#1E1E1E"/></svg>')

_BADGE_COLORS = {
    "pdf": "#E5484D", "doc": "#2F6FEB", "docx": "#2F6FEB", "xls": "#1F9D55", "xlsx": "#1F9D55", "csv": "#1F9D55",
    "ppt": "#E8590C", "pptx": "#E8590C", "zip": "#8E8E93", "rar": "#8E8E93", "7z": "#8E8E93",
    "jpg": "#AF52DE", "jpeg": "#AF52DE", "png": "#AF52DE", "gif": "#AF52DE", "webp": "#AF52DE", "heic": "#AF52DE",
    "mp4": "#FF375F", "mkv": "#FF375F", "mov": "#FF375F", "avi": "#FF375F", "webm": "#FF375F",
    "mp3": "#FF9F0A", "wav": "#FF9F0A", "m4a": "#FF9F0A", "flac": "#FF9F0A",
}

STYLE = """<style>
.fx{text-align:left}
.fx .path{display:flex;align-items:center;flex-wrap:wrap;gap:4px;font-size:22px;font-weight:500;margin:4px 0 4px}
.fx .path a{color:#C7C7CC;text-decoration:none;padding:4px 8px;border-radius:10px}.fx .path a:hover{background:#2F2F33;color:#fff}
.fx .path .sep{color:#6E6E73;font-size:18px}.fx .path .here{display:flex;align-items:center;gap:8px;padding:4px 8px;color:#fff}
.fx .sub{color:#A1A1A6;font-size:13px;margin:0 8px 14px}
.fx h2{font-size:14px;font-weight:600;color:#C7C7CC;margin:22px 8px 10px}
.fx .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px}
.fx .tile{display:flex;align-items:center;gap:12px;background:#2C2C2F;border:1px solid #38383C;border-radius:12px;padding:12px 14px;
  color:#fff;text-decoration:none;min-width:0;transition:background .12s}
.fx .tile{cursor:pointer}.fx .tile:hover{background:#353539}.fx .tile .nm{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:14px;font-weight:500}
.fx .files{border:1px solid #323235;border-radius:12px;overflow:hidden}
.fx .row{display:flex;align-items:center;gap:12px;padding:10px 14px;border-bottom:1px solid #2F2F33;min-width:0}
.fx .row:last-child{border-bottom:none}.fx .row:hover{background:#2A2A2D}
.fx .row a.nm{color:#fff;text-decoration:none;font-size:14px;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fx .row a.nm:hover{color:#409CFF}.fx .row .sz{color:#A1A1A6;font-size:12px;white-space:nowrap;width:72px;text-align:right}
.fx .badge{flex:0 0 auto;width:30px;height:30px;border-radius:7px;display:flex;align-items:center;justify-content:center;
  font-size:9px;font-weight:700;color:#fff;letter-spacing:.2px}
.fx .empty{color:#A1A1A6;font-size:14px;padding:28px 8px;text-align:center}
@media (max-width:560px){.fx .grid{grid-template-columns:1fr 1fr}.fx .path{font-size:18px}.fx .row .sz{display:none}}
</style>"""


def natural_key(name: str) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def _badge(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    color = _BADGE_COLORS.get(ext, "#5E5CE6")
    return f'<span class="badge" style="background:{color}">{escape((ext or "file")[:4].upper())}</span>'


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} PB"


def tree_size(db, folder_id: int) -> int:
    """Bytes in every file below folder_id that a zip download would include."""
    total = 0
    pending = [folder_id]
    while pending:
        for c in db.children(pending.pop()):
            if c.trashed_at is not None or c.broken:
                continue
            if c.is_dir:
                pending.append(c.id)
            elif c.status == "ready":
                total += c.size
    return total


def folder_listing(db, root_id: int, cur, children: list, s_base: str) -> str:
    """Path bar, Folders grid and Files list, plus Select all / zip download. Expects _PREVIEW_MODAL on the page."""
    chain = db.ancestors(cur.id)
    idx = next((i for i, a in enumerate(chain) if a.id == root_id), len(chain) - 1)
    trail = chain[idx:]
    crumbs = []
    for a in trail[:-1]:
        crumbs.append(f'<a href="{s_base}?folder={a.id}">{escape(a.name)}</a><span class="sep">&rsaquo;</span>')
    crumbs.append(f'<span class="here">{_SHARED_SVG if cur.id == root_id else ""}{escape(cur.name)}</span>')
    folders = sorted((c for c in children if c.is_dir), key=lambda c: natural_key(c.name))
    files = sorted((c for c in children if not c.is_dir), key=lambda c: natural_key(c.name))
    counts = []
    if folders:
        counts.append(f"{len(folders)} folder{'s' if len(folders) != 1 else ''}")
    if files:
        counts.append(f"{len(files)} file{'s' if len(files) != 1 else ''}")
    out = [STYLE, '<div class="fx">', f'<div class="path">{"".join(crumbs)}</div>',
           f'<div class="sub">{" · ".join(counts) or "Empty folder"}</div>']
    if children:
        total = tree_size(db, cur.id)
        out.append(
            '<div class="bar"><label><input type="checkbox" class="chk" id="all" onchange="tog(this.checked)">Select all</label>'
            '<div style="display:flex;gap:8px;flex-wrap:wrap">'
            '<button class="zbtn" id="sel" disabled onclick="dlSel()">Download selected (.zip)</button>'
            f'<a class="zbtn p" href="{s_base}/zip?folder={cur.id}">Download all (.zip) &middot; {_human(total)}</a></div></div>')
    if folders:
        out.append("<h2>Folders</h2><div class=\"grid\">")
        for c in folders:
            href = f"{s_base}?folder={c.id}"
            out.append(f'<div class="tile" role="link" tabindex="0" title="{escape(c.name)}" data-href="{escape(href)}" '
                       'onclick="location.href=this.dataset.href" '
                       'onkeydown="if(event.key===\'Enter\')location.href=this.dataset.href">'
                       f'{_FOLDER_SVG}<a class="nm" href="{escape(href)}" style="color:#fff;text-decoration:none">{escape(c.name)}</a>'
                       f'<input type="checkbox" class="chk pick" value="{c.id}" onclick="event.stopPropagation()" '
                       'onchange="upd()"></div>')
        out.append("</div>")
    if files:
        out.append("<h2>Files</h2><div class=\"files\">")
        for c in files:
            furl = f"{s_base}/file/{c.id}"
            out.append(f'<div class="row"><input type="checkbox" class="chk pick" value="{c.id}" onchange="upd()">{_badge(c.name)}'
                       f'<a class="nm" href="{furl}" onclick="return openPv(this.href,this.textContent)" title="{escape(c.name)}">'
                       f'{escape(c.name)}</a><span class="sz">{_human(c.size)}</span>'
                       f'<a class="dl" href="{furl}">Download</a></div>')
        out.append("</div>")
    if not children:
        out.append('<div class="empty">This folder is empty.</div>')
    out.append("</div>")
    if children:
        out.append(
            '<script>function boxes(){return Array.from(document.querySelectorAll(".fx .pick"))}'
            'function upd(){var b=boxes(),c=b.filter(x=>x.checked).length;var s=document.getElementById("sel");s.disabled=c===0;'
            's.textContent=c?"Download selected ("+c+") (.zip)":"Download selected (.zip)";'
            'document.getElementById("all").checked=b.length>0&&c===b.length}'
            'function tog(v){boxes().forEach(x=>x.checked=v);upd()}'
            'function dlSel(){var ids=boxes().filter(x=>x.checked).map(x=>x.value);'
            f'if(ids.length)location.href="{s_base}/zip?folder={cur.id}&ids="+ids.join(",")}}</script>')
    return "".join(out)

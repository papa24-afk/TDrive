"""Turns Word, Excel and PowerPoint files into simple HTML so they can be read inside TDrive without Office."""
import io
import re
import zipfile
from html import escape
from xml.etree import ElementTree as ET

OFFICE_EXTS = {"docx", "docm", "xlsx", "xlsm", "pptx", "pptm"}
OFFICE_LIMIT = 60 * 1024 * 1024
MAX_PART = 80 * 1024 * 1024
MAX_ROWS = 2000
MAX_COLS = 60

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"

STYLE = """
body { font-family: 'Segoe UI', Roboto, Arial, sans-serif; font-size: 14px; line-height: 1.5; color: #1f2328;
       background: #ffffff; margin: 0; padding: 24px; }
h1 { font-size: 24px; margin: 18px 0 8px; } h2 { font-size: 20px; margin: 16px 0 6px; }
h3 { font-size: 17px; margin: 14px 0 6px; } p { margin: 0 0 8px; }
table { border-collapse: collapse; margin: 6px 0 16px; }
td, th { border: 1px solid #d0d7de; padding: 4px 8px; vertical-align: top; }
th { background: #f3f4f6; font-weight: 600; color: #57606a; }
.sheet { font-size: 16px; font-weight: 600; margin: 18px 0 6px; }
.slide { border: 1px solid #d0d7de; border-radius: 8px; padding: 14px 18px; margin: 0 0 16px; }
.slide-no { color: #57606a; font-size: 12px; margin-bottom: 6px; }
.note { color: #57606a; font-size: 12px; margin-top: 10px; }
"""


class OfficeError(Exception):
    pass


def office_ext(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return ext if ext in OFFICE_EXTS else ""


def _read(z: zipfile.ZipFile, name: str) -> bytes:
    info = z.getinfo(name)
    if info.file_size > MAX_PART:
        raise OfficeError("This document is too large to show here")
    return z.read(info)


def _xml(z: zipfile.ZipFile, name: str):
    return ET.fromstring(_read(z, name))


def _page(body: str) -> str:
    return f"<html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>" \
           f"<style>{STYLE}</style></head><body>{body}</body></html>"


def _docx_runs(p) -> str:
    out = []
    for r in p.iter():
        if r.tag != _W + "r":
            continue
        rpr = r.find(_W + "rPr")
        bold = rpr is not None and rpr.find(_W + "b") is not None and rpr.find(_W + "b").get(_W + "val") not in ("0", "false")
        italic = rpr is not None and rpr.find(_W + "i") is not None and rpr.find(_W + "i").get(_W + "val") not in ("0", "false")
        under = rpr is not None and rpr.find(_W + "u") is not None and rpr.find(_W + "u").get(_W + "val") not in ("none", None)
        text = []
        for el in r:
            if el.tag == _W + "t":
                text.append(escape(el.text or ""))
            elif el.tag == _W + "tab":
                text.append("&emsp;")
            elif el.tag in (_W + "br", _W + "cr"):
                text.append("<br>")
        s = "".join(text)
        if not s:
            continue
        if bold:
            s = f"<b>{s}</b>"
        if italic:
            s = f"<i>{s}</i>"
        if under:
            s = f"<u>{s}</u>"
        out.append(s)
    return "".join(out)


def _docx_paragraph(p) -> str:
    ppr = p.find(_W + "pPr")
    style = ""
    listed = False
    align = ""
    if ppr is not None:
        st = ppr.find(_W + "pStyle")
        style = (st.get(_W + "val") or "") if st is not None else ""
        listed = ppr.find(_W + "numPr") is not None
        jc = ppr.find(_W + "jc")
        if jc is not None and jc.get(_W + "val") in ("center", "right"):
            align = f" style='text-align:{jc.get(_W + 'val')}'"
    text = _docx_runs(p)
    m = re.match(r"(?i)heading\s*([1-6])$", style) or re.match(r"(?i)^title$", style)
    if m and text:
        level = int(m.group(1)) if m.groups() else 1
        level = min(level, 3)
        return f"<h{level}{align}>{text}</h{level}>"
    if listed and text:
        return f"<p{align}>&bull;&nbsp;{text}</p>"
    return f"<p{align}>{text or '&nbsp;'}</p>"


def _docx_block(el) -> str:
    if el.tag == _W + "p":
        return _docx_paragraph(el)
    if el.tag == _W + "tbl":
        rows = []
        for tr in el.findall(_W + "tr"):
            cells = []
            for tc in tr.findall(_W + "tc"):
                span = 1
                tcpr = tc.find(_W + "tcPr")
                if tcpr is not None and tcpr.find(_W + "gridSpan") is not None:
                    span = int(tcpr.find(_W + "gridSpan").get(_W + "val") or 1)
                inner = "".join(_docx_block(c) for c in tc)
                cells.append(f"<td colspan='{span}'>{inner}</td>" if span > 1 else f"<td>{inner}</td>")
            rows.append("<tr>" + "".join(cells) + "</tr>")
        return "<table>" + "".join(rows) + "</table>"
    if el.tag == _W + "sdt":
        content = el.find(_W + "sdtContent")
        return "".join(_docx_block(c) for c in content) if content is not None else ""
    return ""


def docx_html(z: zipfile.ZipFile) -> str:
    root = _xml(z, "word/document.xml")
    body = root.find(_W + "body")
    if body is None:
        return _page("<p>This document is empty.</p>")
    return _page("".join(_docx_block(el) for el in body))


def _col_index(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1


def _col_name(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _rels(z: zipfile.ZipFile, path: str) -> dict:
    folder, _, base = path.rpartition("/")
    rel = f"{folder}/_rels/{base}.rels"
    if rel not in z.namelist():
        return {}
    out = {}
    for r in _xml(z, rel).findall(_PR + "Relationship"):
        target = r.get("Target") or ""
        if target.startswith("/"):
            target = target[1:]
        elif not target.startswith(folder + "/"):
            target = f"{folder}/{target}"
        out[r.get("Id")] = target
    return out


def _number(v: str) -> str:
    try:
        f = float(v)
    except ValueError:
        return v
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    return f"{f:.10g}"


def xlsx_html(z: zipfile.ZipFile) -> str:
    names = set(z.namelist())
    shared: list[str] = []
    if "xl/sharedStrings.xml" in names:
        for si in _xml(z, "xl/sharedStrings.xml").findall(_S + "si"):
            shared.append("".join(t.text or "" for t in si.iter(_S + "t")))
    book = _xml(z, "xl/workbook.xml")
    rels = _rels(z, "xl/workbook.xml")
    parts = []
    sheets = book.find(_S + "sheets")
    for sheet in (sheets if sheets is not None else []):
        if sheet.get("state") in ("hidden", "veryHidden"):
            continue
        target = rels.get(sheet.get(_R + "id"))
        if not target or target not in names:
            continue
        grid: dict[int, dict[int, str]] = {}
        width = 0
        cut = False
        root = _xml(z, target)
        data = root.find(_S + "sheetData")
        for row in (data if data is not None else []):
            r = int(row.get("r") or (max(grid) + 2 if grid else 1)) - 1
            if r >= MAX_ROWS:
                cut = True
                break
            col = -1
            for c in row.findall(_S + "c"):
                ref = c.get("r")
                col = _col_index(ref) if ref else col + 1
                if col >= MAX_COLS:
                    cut = True
                    continue
                kind = c.get("t")
                v = c.find(_S + "v")
                if kind == "s" and v is not None:
                    try:
                        text = shared[int(v.text)]
                    except (ValueError, IndexError):
                        text = ""
                elif kind == "inlineStr":
                    text = "".join(t.text or "" for t in c.iter(_S + "t"))
                elif kind == "b" and v is not None:
                    text = "TRUE" if v.text == "1" else "FALSE"
                elif v is not None and v.text is not None:
                    text = v.text if kind in ("str", "e") else _number(v.text)
                else:
                    continue
                if text != "":
                    grid.setdefault(r, {})[col] = text
                    width = max(width, col + 1)
        title = f"<div class='sheet'>{escape(sheet.get('name') or 'Sheet')}</div>"
        if not grid:
            parts.append(title + "<p class='note'>This sheet is empty.</p>")
            continue
        height = max(grid) + 1
        head = "<tr><th></th>" + "".join(f"<th>{_col_name(i)}</th>" for i in range(width)) + "</tr>"
        body = []
        for r in range(height):
            cells = grid.get(r, {})
            body.append(f"<tr><th>{r + 1}</th>" + "".join(f"<td>{escape(cells.get(i, ''))}</td>" for i in range(width)) + "</tr>")
        note = f"<p class='note'>Showing the first {MAX_ROWS} rows and {MAX_COLS} columns.</p>" if cut else ""
        parts.append(title + "<table>" + head + "".join(body) + "</table>" + note)
    return _page("".join(parts) or "<p>This workbook is empty.</p>")


def pptx_html(z: zipfile.ZipFile) -> str:
    slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    parts = []
    for i, name in enumerate(slides, 1):
        root = _xml(z, name)
        paras = []
        for p in root.iter(_A + "p"):
            text = "".join(escape(t.text or "") for t in p.iter(_A + "t"))
            if text.strip():
                paras.append(f"<p>{text}</p>")
        parts.append(f"<div class='slide'><div class='slide-no'>Slide {i}</div>{''.join(paras) or '<p>&nbsp;</p>'}</div>")
    return _page("".join(parts) or "<p>This presentation has no slides.</p>")


def office_html(name: str, data: bytes) -> str:
    ext = office_ext(name)
    if not ext:
        raise OfficeError("This file type can't be shown here")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if ext.startswith("doc"):
                return docx_html(z)
            if ext.startswith("xls"):
                return xlsx_html(z)
            return pptx_html(z)
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise OfficeError("This file looks damaged or is not a real Office document") from e

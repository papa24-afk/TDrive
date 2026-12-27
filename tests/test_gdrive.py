import hashlib
import json
import os
import time

import httpx

from tdrive.config import Settings
from tdrive.engine import Engine
import pytest

from tdrive.gdrive import (FOLDER, GoogleAuth, GoogleDrive, GoogleMove, PublicDrive, importable, parse_link, picked,
                           resolve_link)

CHUNK = 64 * 1024


class FakeGoogle:
    def __init__(self):
        self.files = {}
        self.trashed = set()
        self.calls = 0

    def add(self, fid, name, parent, mime="application/octet-stream", data=b"", owned=True, md5=None):
        self.files[fid] = {"id": fid, "name": name, "parent": parent, "mimeType": mime, "data": data,
                           "ownedByMe": owned, "md5": md5 if md5 is not None else hashlib.md5(data).hexdigest()}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        assert request.headers["Authorization"] == "Bearer test-token"
        path = request.url.path
        if path.endswith("/about"):
            return httpx.Response(200, json={"user": {"displayName": "Me"},
                                             "storageQuota": {"limit": "100", "usage": "90"}})
        if path.endswith("/files") and request.method == "GET":
            q = request.url.params["q"]
            parent = q.split("'")[1]
            out = []
            for f in self.files.values():
                if f["parent"] == parent and f["id"] not in self.trashed:
                    entry = {k: f[k] for k in ("id", "name", "mimeType", "ownedByMe")}
                    if f["mimeType"] != FOLDER and not f["mimeType"].startswith("application/vnd.google-apps."):
                        entry["size"] = str(len(f["data"]))
                        entry["md5Checksum"] = f["md5"]
                    out.append(entry)
            return httpx.Response(200, json={"files": out})
        if path.endswith("/export"):
            fid = path.rsplit("/", 2)[1]
            return httpx.Response(200, content=b"EXPORTED:" + self.files[fid]["name"].encode())
        fid = path.rsplit("/", 1)[1]
        if request.method == "GET" and "alt" not in request.url.params:
            f = self.files.get(fid)
            if f is None:
                return httpx.Response(404, json={"error": "notFound"})
            entry = {k: f[k] for k in ("id", "name", "mimeType", "ownedByMe")}
            if f["mimeType"] != FOLDER and not f["mimeType"].startswith("application/vnd.google-apps."):
                entry["size"] = str(len(f["data"]))
                entry["md5Checksum"] = f["md5"]
            return httpx.Response(200, json=entry)
        if request.method == "PATCH":
            assert json.loads(request.content) == {"trashed": True}
            self.trashed.add(fid)
            return httpx.Response(200, json={"id": fid})
        if request.url.params.get("alt") == "media":
            return httpx.Response(200, content=self.files[fid]["data"])
        return httpx.Response(404)


def make_engine(tmp_path):
    eng = Engine(tmp_path, Settings(), demo=True, chunk_size=CHUNK)
    eng.start()
    eng.run_sync(eng.create_vault("google-pw"))
    eng.run_sync(eng.open_storage())
    eng.transport.latency = 0
    (tmp_path / "google_client.json").write_text(json.dumps({"client_id": "c", "client_secret": "s"}))
    (tmp_path / "google_token.json").write_text(json.dumps(
        {"access_token": "test-token", "refresh_token": "r", "expires_at": time.time() + 3600}))
    return eng


def run_move(eng, fake, sources, remove=True):
    auth = GoogleAuth(eng.base)

    async def go():
        drive = GoogleDrive(auth, httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
        try:
            return await GoogleMove(eng, drive, sources, remove).run()
        finally:
            await drive.close()
    return eng.run_sync(go(), timeout=60)


def read_all(eng, rec):
    async def collect():
        out = bytearray()
        async for piece in eng.iter_range(rec, 0, rec.size - 1):
            out += piece
        return bytes(out)
    return bytes() if rec.size == 0 else eng.run_sync(collect())


def test_move_copies_checks_and_trashes(tmp_path):
    eng = make_engine(tmp_path)
    fake = FakeGoogle()
    photo = os.urandom(CHUNK * 2 + 123)
    fake.add("f1", "Photos", "root", FOLDER)
    fake.add("p1", "beach.jpg", "f1", "image/jpeg", photo)
    fake.add("f2", "Trips", "f1", FOLDER)
    fake.add("p2", "notes/2024.txt", "f2", "text/plain", b"hello")
    fake.add("e1", "empty.bin", "root", data=b"")
    fake.add("d1", "Plan", "root", "application/vnd.google-apps.document")
    fake.add("s1", "shared.pdf", "root", "application/pdf", b"shared", owned=False)
    fake.add("b1", "broken.bin", "root", data=b"abc", md5="0" * 32)

    result = run_move(eng, fake, [("root", "")])
    try:
        assert result["phase"] == "done", result
        assert result["skipped_native"] == 1
        assert result["skipped_shared"] == 1
        assert [f["name"] for f in result["failed"]] == ["broken.bin"]
        assert fake.trashed == {"p1", "p2", "e1"}
        assert result["freed"] == len(photo) + 5

        rec = eng.db.resolve_path("/Google Drive/Photos/beach.jpg")
        assert rec is not None and read_all(eng, rec) == photo
        assert len(eng.db.chunks(rec.id)) == 3
        assert read_all(eng, eng.db.resolve_path("/Google Drive/Photos/Trips/notes_2024.txt")) == b"hello"
        assert eng.db.resolve_path("/Google Drive/empty.bin").size == 0
        assert eng.db.resolve_path("/Google Drive/shared.pdf") is not None
        assert eng.db.resolve_path("/Google Drive/broken.bin") is None

        again = run_move(eng, fake, [("root", "")])
        assert again["files_total"] == 2
        assert eng.db.resolve_path("/Google Drive/shared (1).pdf") is None
        assert fake.trashed == {"p1", "p2", "e1"}
    finally:
        eng.shutdown()


def test_copy_only_keeps_google_files_and_selected_folder(tmp_path):
    eng = make_engine(tmp_path)
    fake = FakeGoogle()
    fake.add("f1", "Work", "root", FOLDER)
    fake.add("w1", "a.txt", "f1", "text/plain", b"work")
    fake.add("x1", "other.txt", "root", "text/plain", b"skip me")
    try:
        result = run_move(eng, fake, [("f1", "Work")], remove=False)
        assert result["phase"] == "done", result
        assert fake.trashed == set()
        assert read_all(eng, eng.db.resolve_path("/Google Drive/Work/a.txt")) == b"work"
        assert eng.db.resolve_path("/Google Drive/other.txt") is None
        assert run_move(eng, fake, [("f1", "Work")], remove=False)["files_total"] == 0
    finally:
        eng.shutdown()

def test_sign_in_uses_local_redirect_and_saves_token(tmp_path, monkeypatch):
    import threading
    import urllib.parse
    import urllib.request

    (tmp_path / "c.json").write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "sec"}}))
    auth = GoogleAuth(tmp_path)
    auth.set_client(str(tmp_path / "c.json"))
    sent = {}

    def fake_post(url, data, timeout):
        sent.update(data)
        return httpx.Response(200, json={"access_token": "a", "refresh_token": "r", "expires_in": 3600})

    monkeypatch.setattr(httpx, "post", fake_post)

    def browser(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
        back = q["redirect_uri"][0] + "/?" + urllib.parse.urlencode({"code": "xyz", "state": q["state"][0]})
        threading.Thread(target=lambda: urllib.request.urlopen(back).read(), daemon=True).start()

    auth.authorize(browser, timeout=10)
    assert auth.connected
    assert sent["code"] == "xyz" and sent["client_id"] == "cid" and sent["code_verifier"]
    assert GoogleAuth(tmp_path).connected


def test_parse_share_links():
    fid = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    assert parse_link(f"https://drive.google.com/drive/mobile/folders/{fid}?usp=sharing") == (fid, "")
    assert parse_link(f"https://drive.google.com/drive/u/0/folders/{fid}") == (fid, "")
    assert parse_link(f"drive.google.com/drive/folders/{fid}?resourcekey=0-abc") == (fid, "0-abc")
    assert parse_link(f"https://drive.google.com/file/d/{fid}/view?usp=drive_link") == (fid, "")
    assert parse_link(f"https://drive.google.com/open?id={fid}") == (fid, "")
    assert parse_link(f"https://docs.google.com/document/d/{fid}/edit") == (fid, "")
    with pytest.raises(ValueError):
        parse_link("https://example.com/folders/abcdefghijklmnop")
    with pytest.raises(ValueError):
        parse_link("not a link")


def run_import(eng, fake, url):
    auth = GoogleAuth(eng.base)

    async def go():
        drive = GoogleDrive(auth, httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
        try:
            sources, files, name, _meta = await resolve_link(drive, url)
            return await GoogleMove(eng, drive, sources, False, files=files, export_native=True).run()
        finally:
            await drive.close()
    return eng.run_sync(go(), timeout=60)


def test_import_shared_folder_link_exports_google_docs(tmp_path):
    eng = make_engine(tmp_path)
    fake = FakeGoogle()
    fake.add("Shared1AbCdEfGhIj", "Class resources", "someone", FOLDER, owned=False)
    fake.add("l1", "Level 100", "Shared1AbCdEfGhIj", FOLDER, owned=False)
    fake.add("pdf1", "Outline.pdf", "l1", "application/pdf", b"%PDF-1.4 outline", owned=False)
    fake.add("doc1", "Timetable", "l1", "application/vnd.google-apps.spreadsheet", owned=False)
    fake.add("form1", "Survey", "l1", "application/vnd.google-apps.form", owned=False)
    url = "https://drive.google.com/drive/mobile/folders/Shared1AbCdEfGhIj?usp=sharing"
    try:
        result = run_import(eng, fake, url)
        assert result["phase"] == "done", result
        assert fake.trashed == set()
        assert read_all(eng, eng.db.resolve_path("/Google Drive/Class resources/Level 100/Outline.pdf")) == b"%PDF-1.4 outline"
        sheet = eng.db.resolve_path("/Google Drive/Class resources/Level 100/Timetable.xlsx")
        assert sheet is not None and read_all(eng, sheet) == b"EXPORTED:Timetable"
        assert result["skipped_native"] == 1
        assert run_import(eng, fake, url)["files_total"] == 0
    finally:
        eng.shutdown()


def test_import_single_file_link(tmp_path):
    eng = make_engine(tmp_path)
    fake = FakeGoogle()
    fake.add("File9AbCdEfGhIjK", "Handbook.pdf", "someone", "application/pdf", b"handbook", owned=False)
    try:
        result = run_import(eng, fake, "https://drive.google.com/file/d/File9AbCdEfGhIjK/view?usp=sharing")
        assert result["phase"] == "done", result
        assert read_all(eng, eng.db.resolve_path("/Google Drive/Handbook.pdf")) == b"handbook"
    finally:
        eng.shutdown()

def test_import_only_the_picked_folders_and_files(tmp_path):
    eng = make_engine(tmp_path)
    fake = FakeGoogle()
    fake.add("Shared1AbCdEfGhIj", "Class resources", "someone", FOLDER, owned=False)
    fake.add("l1", "Level 100", "Shared1AbCdEfGhIj", FOLDER, owned=False)
    fake.add("l3", "Level 300", "Shared1AbCdEfGhIj", FOLDER, owned=False)
    fake.add("sem1", "First semester", "l3", FOLDER, owned=False)
    fake.add("stat", "Course 101", "sem1", FOLDER, owned=False)
    fake.add("q1", "past questions.pdf", "stat", "application/pdf", b"pq", owned=False)
    fake.add("q2", "slides.pptx", "sem1", "application/pdf", b"slides", owned=False)
    fake.add("q3", "skip me.pdf", "sem1", "application/pdf", b"no", owned=False)
    fake.add("t1", "Timetable", "l3", "application/vnd.google-apps.spreadsheet", owned=False)
    fake.add("f1", "Survey", "l3", "application/vnd.google-apps.form", owned=False)
    fake.add("x1", "level 100 notes.pdf", "l1", "application/pdf", b"not wanted", owned=False)
    auth = GoogleAuth(eng.base)

    async def go():
        drive = GoogleDrive(auth, httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
        try:
            _s, _f, name, meta = await resolve_link(
                drive, "https://drive.google.com/drive/folders/Shared1AbCdEfGhIj?usp=sharing")
            level3 = [m for m in await drive.children("Shared1AbCdEfGhIj") if m["name"] == "Level 300"][0]
            l3_kids = [m for m in await drive.children("l3") if importable(m)]
            assert sorted(m["name"] for m in l3_kids) == ["First semester", "Timetable"]
            sem1 = [m for m in l3_kids if m["name"] == "First semester"][0]
            sem_kids = {m["name"]: m for m in await drive.children("sem1")}
            tree = [{"meta": meta, "state": "some", "children": [
                {"meta": {"id": "l1", "name": "Level 100", "mimeType": FOLDER}, "state": "none", "children": []},
                {"meta": level3, "state": "some", "children": [
                    {"meta": sem1, "state": "some", "children": [
                        {"meta": sem_kids["Course 101"], "state": "all", "children": []},
                        {"meta": sem_kids["slides.pptx"], "state": "all", "children": []},
                        {"meta": sem_kids["skip me.pdf"], "state": "none", "children": []}]},
                    {"meta": [m for m in l3_kids if m["name"] == "Timetable"][0], "state": "all",
                     "children": []}]}]}]
            sources, files = picked(tree)
            assert sources == [("stat", "Course 101", "Class resources/Level 300/First semester")]
            assert sorted(f.name for f in files) == ["Timetable", "slides.pptx"]
            return await GoogleMove(eng, drive, sources, False, files=files, export_native=True).run()
        finally:
            await drive.close()

    try:
        result = eng.run_sync(go(), timeout=60)
        assert result["phase"] == "done", result
        base = "/Google Drive/Class resources/Level 300"
        assert read_all(eng, eng.db.resolve_path(f"{base}/First semester/Course 101/past questions.pdf")) == b"pq"
        assert read_all(eng, eng.db.resolve_path(f"{base}/First semester/slides.pptx")) == b"slides"
        assert read_all(eng, eng.db.resolve_path(f"{base}/Timetable.xlsx")) == b"EXPORTED:Timetable"
        assert eng.db.resolve_path(f"{base}/First semester/skip me.pdf") is None
        assert eng.db.resolve_path("/Google Drive/Class resources/Level 100") is None
        assert result["files_total"] == 3
    finally:
        eng.shutdown()

class FakePublicGoogle:
    """Serves Google's public folder view, file downloads and Docs exports the way drive.google.com does."""

    def __init__(self):
        self.folders = {}
        self.files = {}
        self.docs = {}

    def entry(self, fid, name, href, mime):
        return (f'<div class="flip-entry" id="entry-{fid}" tabindex="0" role="link"><div class="flip-entry-info">'
                f'<a href="{href}" target="_blank"><div class="flip-entry-list-icon"><img src="https://drive-third'
                f'party.googleusercontent.com/16/type/{mime}" alt=""/></div><div class="flip-entry-title">{name}'
                f'</div></a></div></div>')

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.path == "/embeddedfolderview":
            fid = url.params["id"]
            if fid not in self.folders:
                return httpx.Response(404)
            name, kids = self.folders[fid]
            body = "".join(kids)
            return httpx.Response(200, text=f"<html><head><title>{name}</title></head><body><div class=\"flip-entries\">"
                                            f"{body}</div></body></html>", headers={"content-type": "text/html"})
        if url.host == "drive.usercontent.google.com":
            fid = url.params["id"]
            if fid not in self.files:
                return httpx.Response(200, text="<html>not a file</html>", headers={"content-type": "text/html"})
            name, data = self.files[fid]
            return httpx.Response(200, content=data, headers={
                "content-type": "application/octet-stream",
                "content-disposition": f'attachment; filename="{name}"'})
        if url.host == "docs.google.com" and "/export" in url.path:
            fid = url.path.split("/d/")[1].split("/")[0]
            return httpx.Response(200, content=b"DOCX:" + self.docs[fid].encode(),
                                  headers={"content-type": "application/octet-stream"})
        return httpx.Response(404)


def test_public_link_import_without_sign_in(tmp_path):
    eng = make_engine(tmp_path)
    (tmp_path / "google_token.json").unlink()
    g = FakePublicGoogle()
    folder = "application/vnd.google-apps.folder"
    g.folders["Pub1AbCdEfGhIjKl"] = ("Class resources", [
        g.entry("L4AbCdEfGhIjKlMn", "Level 400", "https://drive.google.com/drive/folders/L4AbCdEfGhIjKlMn", folder),
        g.entry("L1AbCdEfGhIjKlMn", "Level 100", "https://drive.google.com/drive/folders/L1AbCdEfGhIjKlMn", folder)])
    g.folders["L1AbCdEfGhIjKlMn"] = ("Level 100", [])
    g.folders["L4AbCdEfGhIjKlMn"] = ("Level 400", [
        g.entry("Dx1AbCdEfGhIjKlM", "Courses &amp; credits.docx",
                "https://drive.google.com/file/d/Dx1AbCdEfGhIjKlM/view?usp=drive_web",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        g.entry("Gd1AbCdEfGhIjKlM", "Timetable", "https://docs.google.com/document/d/Gd1AbCdEfGhIjKlM/edit?usp=drive_web",
                "application/vnd.google-apps.document"),
        g.entry("Fm1AbCdEfGhIjKlM", "Survey", "https://docs.google.com/forms/d/Fm1AbCdEfGhIjKlM/edit",
                "application/vnd.google-apps.form")])
    big = os.urandom(CHUNK * 3 + 11)
    g.files["Dx1AbCdEfGhIjKlM"] = ("Courses & credits.docx", big)
    g.docs["Gd1AbCdEfGhIjKlM"] = "Timetable"

    async def go():
        drive = PublicDrive(httpx.AsyncClient(transport=httpx.MockTransport(g.handler), follow_redirects=True))
        try:
            sources, files, name, meta = await resolve_link(
                drive, "https://drive.google.com/drive/folders/Pub1AbCdEfGhIjKl?usp=sharing")
            assert (name, meta["mimeType"]) == ("Class resources", FOLDER)
            top = await drive.children(meta["id"])
            assert [m["name"] for m in top] == ["Level 400", "Level 100"]
            l4 = await drive.children("L4AbCdEfGhIjKlMn")
            assert [m["name"] for m in l4 if importable(m)] == ["Courses & credits.docx", "Timetable"]
            tree = [{"meta": meta, "state": "some", "children": [
                {"meta": top[0], "state": "all", "children": []},
                {"meta": top[1], "state": "none", "children": []}]}]
            sources, files = picked(tree)
            first = await GoogleMove(eng, drive, sources, False, files=files, export_native=True).run()
            again = await GoogleMove(eng, drive, sources, False, files=files, export_native=True).run()
            _s, single, single_name, _m = await resolve_link(
                drive, "https://drive.google.com/file/d/Dx1AbCdEfGhIjKlM/view?usp=sharing")
            return first, again, single, single_name
        finally:
            await drive.close()

    try:
        first, again, single, single_name = eng.run_sync(go(), timeout=60)
        assert first["phase"] == "done", first
        assert first["files_total"] == 2 and first["bytes_done"] == len(big) and not first["failed"]
        assert first["skipped_native"] == 1
        base = "/Google Drive/Class resources/Level 400"
        assert read_all(eng, eng.db.resolve_path(f"{base}/Courses & credits.docx")) == big
        assert read_all(eng, eng.db.resolve_path(f"{base}/Timetable.docx")) == b"DOCX:Timetable"
        assert eng.db.resolve_path("/Google Drive/Class resources/Level 100") is None
        assert again["files_total"] == 0
        assert single_name == "Courses & credits.docx" and single[0].size == len(big)
    finally:
        eng.shutdown()

def test_a_loose_file_ticked_in_my_drive_moves_as_a_file(tmp_path):
    eng = make_engine(tmp_path)
    fake = FakeGoogle()
    fake.add("x1", "report.pdf", "root", "application/pdf", b"a loose file")

    async def go():
        drive = GoogleDrive(GoogleAuth(eng.base), httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
        try:
            sources, files = picked([{"meta": m, "state": "all"} for m in await drive.children("root")])
            return await GoogleMove(eng, drive, sources, True, files=files).run()
        finally:
            await drive.close()
    try:
        assert eng.run_sync(go(), timeout=60)["files_done"] == 1
        rec = eng.db.resolve_path("/Google Drive/report.pdf")
        assert not rec.is_dir and read_all(eng, rec) == b"a loose file" and fake.trashed == {"x1"}
    finally:
        eng.shutdown()
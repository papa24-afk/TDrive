import base64
import json
import os
import time

import httpx
import pytest

from tdrive.gdrive import FOLDER, GoogleMove, picked
from tdrive.links import ICloudLinks, LinkError, OneDriveLinks, link_service, resolve_link
from test_gdrive import CHUNK, make_engine, read_all

PERSONAL = "my.microsoftpersonalcontent.com"
SCHOOL = "uni-my.sharepoint.com"


class FakeOneDrive:
    """Personal and school OneDrive: folders by item id, a visitor token or cookie, and paged listings."""

    def __init__(self, host):
        self.host = host
        self.shares = {}
        self.items = {}
        self.kids = {}
        self.tokens = 0
        self.valid = ""
        self.redeemed = set()
        self.next_host = host

    def add(self, iid, name, parent=None, data=None, listed=None, **extra):
        item = {"id": iid, "name": name, "parentReference": {"driveId": "D!1"}, **extra}
        if data is not None:
            item.update(file={"mimeType": "application/pdf"}, size=len(data) if listed is None else listed)
        elif not extra:
            item["folder"] = {"childCount": 0}
        self.items[iid] = (item, data)
        if parent:
            self.kids.setdefault(parent, []).append(iid)

    def handler(self, request):
        url, path = request.url, request.url.path
        if url.host == "api-badgerp.svc.ms":
            self.tokens += 1
            self.valid = f"t{self.tokens}"
            self.redeemed = set()
            return httpx.Response(200, json={"token": self.valid})
        assert url.host == self.host
        if path.startswith("/content/"):
            assert "authorization" not in request.headers
            return httpx.Response(200, content=self.items[path.rsplit("/", 1)[1]][1])
        if path.startswith("/:"):
            return httpx.Response(200, text="page", headers={"set-cookie": "FedAuth=visitor; path=/"})
        if self.host == PERSONAL:
            allowed = request.headers.get("authorization") == f"Badger {self.valid}"
        else:
            allowed = "FedAuth=visitor" in request.headers.get("cookie", "") and "authorization" not in request.headers
        if not allowed:
            return httpx.Response(401, json={})
        if "/shares/" in path:
            enc = path.split("/shares/u!")[1].split("/")[0]
            link = base64.urlsafe_b64decode(enc + "=" * (-len(enc) % 4)).decode()
            if link not in self.shares:
                return httpx.Response(404, json={})
            self.redeemed.add(link)
            return httpx.Response(200, json=self.items[self.shares[link]][0])
        if not self.redeemed:
            return httpx.Response(403, json={})
        iid = path.split("/items/")[1].split("/")[0]
        if path.endswith("/children"):
            start = int(url.params.get("skip", 0))
            ids = self.kids.get(iid, [])
            body = {"value": [self.items[i][0] for i in ids[start:start + 2]]}
            if start + 2 < len(ids):
                body["@odata.nextLink"] = f"https://{self.next_host}{path}?skip={start + 2}"
            return httpx.Response(200, json=body)
        return httpx.Response(200, json=dict(self.items[iid][0], **{
            "@content.downloadUrl": f"https://{self.host}/content/{iid}"}))


class FakeICloud:
    def __init__(self):
        self.files = {}
        self.folders = set()
        self.photos = {}

    def handler(self, request):
        url, path = request.url, request.url.path
        if url.host == "cvws.icloud-content.com":
            data = self.files.get(path.split("/")[2]) or self.photos[path.split("/")[2]]
            return httpx.Response(200, content=data[1])
        body = json.loads(request.content)
        if path.endswith("/records/resolve"):
            guid = body["shortGUIDs"][0]["value"]
            if guid in self.folders:
                return httpx.Response(200, json={"results": [{"rootRecord": {"recordType": "structure", "fields": {}}}]})
            if guid not in self.files:
                return httpx.Response(200, json={"results": [{"serverErrorCode": "NOT_FOUND"}]})
            stem, ext = self.files[guid][0].rsplit(".", 1)
            return httpx.Response(200, json={"results": [{"rootRecord": {"recordType": "content", "fields": {
                "encryptedBasename": {"value": base64.b64encode(stem.encode()).decode()}, "extension": {"value": ext},
                "size": {"value": len(self.files[guid][1])},
                "fileContent": {"value": {"downloadURL": f"https://cvws.icloud-content.com/B/{guid}/${{f}}?s=1"}}}}}]})
        if url.host != "p99-sharedstreams.icloud.com":
            return httpx.Response(330, json={"X-Apple-MMe-Host": "p99-sharedstreams.icloud.com"})
        if path.endswith("/webstream"):
            return httpx.Response(200, json={"streamName": "Trip", "photos": [
                {"photoGuid": f"G-{c}", "derivatives": {
                    "360p": {"checksum": "small", "fileSize": "1", "state": "available"},
                    "PosterFrame": {"checksum": "poster", "fileSize": "99999999", "state": "available"},
                    "720p": {"checksum": c, "fileSize": str(len(d)), "state": "available"}}}
                for c, (_n, d) in self.photos.items()]})
        assert len(body["photoGuids"]) <= 25
        return httpx.Response(200, json={
            "locations": {"cvws.icloud-content.com": {"hosts": ["cvws.icloud-content.com"]}},
            "items": {g[2:]: {"url_location": "cvws.icloud-content.com",
                              "url_path": f"/S/{g[2:]}/{self.photos[g[2:]][0]}?o=1"} for g in body["photoGuids"]}})


def client(fake):
    return httpx.AsyncClient(transport=httpx.MockTransport(fake.handler), follow_redirects=True)


def do_import(eng, reader, url, choose=None):
    async def go():
        sources, files, _name, meta = await resolve_link(reader, url)
        if choose:
            sources, files = picked(await choose(meta))
        return await GoogleMove(eng, reader, sources, False, files=files, export_native=True).run()
    return eng.run_sync(go(), timeout=60)


def test_link_service_knows_each_host():
    assert link_service("https://drive.google.com/drive/folders/abc") == "google"
    assert link_service("1drv.ms/f/s!abc") == "onedrive"
    assert link_service("https://uni-my.sharepoint.com/:f:/g/personal/a/b") == "onedrive"
    assert link_service("https://www.icloud.com/sharedalbum/#B0abcdefgh") == "icloud"
    for bad in ("", "hello", "https://example.com/1drv.ms", "https://notsharepoint.com/x", "https://icloud.com.evil.io/x"):
        with pytest.raises(ValueError):
            link_service(bad)


@pytest.mark.parametrize("host,link", [(PERSONAL, "https://1drv.ms/f/s!Folder?e=1"),
                                       (SCHOOL, f"https://{SCHOOL}/:f:/g/personal/ama/Folder?e=1")])
def test_onedrive_folder_import(tmp_path, host, link):
    eng = make_engine(tmp_path)
    g = FakeOneDrive(host)
    notes, slides = os.urandom(CHUNK * 2 + 7), os.urandom(500)
    g.add("R!1", "Semester 1")
    g.shares[link] = "R!1"
    g.add("N!1", "notes.pdf", "R!1", notes)
    g.add("O!1", "Notebook", "R!1", package={"type": "oneNote"})
    g.add("S!1", "Week 1", "R!1")
    g.add("X!1", "skip.pdf", "R!1", b"no")
    g.add("P!1", "slides.pdf", "S!1", slides, listed=9999)
    reader = OneDriveLinks(client(g))

    async def choose(meta):
        kids = await reader.children(meta["id"])
        assert [k["name"] for k in kids] == ["Week 1", "notes.pdf", "skip.pdf"]
        return [{"meta": meta, "state": "some", "children": [
            {"meta": k, "state": "none" if k["name"] == "skip.pdf" else "all"} for k in kids]}]

    try:
        first = do_import(eng, reader, link, choose)
        assert first["phase"] == "done" and first["files_done"] == 2 and not first["failed"], first
        assert first["bytes_total"] == first["bytes_done"] == len(notes) + len(slides)
        base = "/OneDrive/Semester 1"
        assert read_all(eng, eng.db.resolve_path(f"{base}/notes.pdf")) == notes
        assert read_all(eng, eng.db.resolve_path(f"{base}/Week 1/slides.pdf")) == slides
        assert eng.db.resolve_path(f"{base}/skip.pdf") is None
        assert do_import(eng, reader, link, choose)["files_total"] == 0
    finally:
        eng.shutdown()


def test_onedrive_renews_the_visitor_token_and_refuses_foreign_pages(tmp_path):
    eng = make_engine(tmp_path)
    g = FakeOneDrive(PERSONAL)
    g.add("R!1", "Folder")
    for n in range(3):
        g.add(f"F!{n}", f"{n}.pdf", "R!1", b"x")
    g.shares["https://1drv.ms/f/s!A"] = "R!1"
    redeem = base64.urlsafe_b64encode(b"https://1drv.ms/f/s!A").decode().rstrip("=")
    reader = OneDriveLinks(client(g))
    try:
        meta = eng.run_sync(reader.open(f"https://onedrive.live.com/?redeem={redeem}&cid=1"))
        assert meta["mimeType"] == FOLDER
        g.valid = "expired on the server"
        assert len(eng.run_sync(reader.children(meta["id"]))) == 3
        assert g.tokens == 2
        g.next_host = "evil.example"
        with pytest.raises(LinkError):
            eng.run_sync(reader.children(meta["id"]))
        with pytest.raises(LinkError):
            eng.run_sync(reader.children("evil.example|D!1|R!1"))
        with pytest.raises(LinkError, match="private, expired or gone"):
            eng.run_sync(reader.open("https://1drv.ms/f/s!Gone"))
    finally:
        eng.shutdown()


def test_icloud_file_and_shared_album_import(tmp_path):
    eng = make_engine(tmp_path)
    g = FakeICloud()
    cv = os.urandom(CHUNK + 9)
    g.files["0abcFILEguid"] = ("My résumé.pdf", cv)
    g.folders.add("0abcFOLDERguid")
    g.photos = {f"c{n}": (f"IMG+{n}.JPG", os.urandom(40 + n)) for n in range(30)}
    reader = ICloudLinks(client(g))
    try:
        one = do_import(eng, reader, "https://www.icloud.com/iclouddrive/0abcFILEguid#My_resume")
        assert one["phase"] == "done" and not one["failed"], one
        assert read_all(eng, eng.db.resolve_path("/iCloud/My résumé.pdf")) == cv
        album = do_import(eng, reader, "https://www.icloud.com/sharedalbum/#B0TOKENTOKEN")
        assert album["phase"] == "done" and album["files_done"] == 30 and not album["failed"], album
        assert read_all(eng, eng.db.resolve_path("/iCloud/Trip/IMG 7.JPG")) == g.photos["c7"][1]
        for link, why in (("iclouddrive/0abcFOLDERguid", "single files"), ("iclouddrive/0goneGONEgone", "private"),
                          ("photos/#0abcdefghijk", "Shared Album")):
            with pytest.raises(LinkError, match=why):
                eng.run_sync(reader.open("https://www.icloud.com/" + link))
    finally:
        eng.shutdown()


def test_phone_opens_onedrive_and_icloud_links(tmp_path):
    from test_mobile_bridge import tdrive_mobile

    tdrive_mobile._state.update({"engine": None, "server": None, "port": 0, "jobs": {}, "gdrive": None, "gmove": None})
    tdrive_mobile.init(str(tmp_path / "phone"), "", True)
    eng = tdrive_mobile._engine()
    try:
        eng.run_sync(eng.create_vault("phone-links-pw"))
        eng.run_sync(eng.open_storage())
        eng.transport.latency = 0
        od, ic = FakeOneDrive(PERSONAL), FakeICloud()
        od.add("R!1", "Shared")
        od.add("N!1", "notes.pdf", "R!1", b"onedrive notes")
        od.shares["https://1drv.ms/f/s!A"] = "R!1"
        ic.files["0abcFILEguid"] = ("cv.pdf", b"icloud cv")
        tdrive_mobile._state["links_onedrive"] = OneDriveLinks(client(od))
        tdrive_mobile._state["links_icloud"] = ICloudLinks(client(ic))
        for link, service, path, data in (
                ("https://1drv.ms/f/s!A", "OneDrive", "/OneDrive/Shared/notes.pdf", b"onedrive notes"),
                ("https://www.icloud.com/iclouddrive/0abcFILEguid", "iCloud", "/iCloud/cv.pdf", b"icloud cv")):
            opened = json.loads(tdrive_mobile.gdrive_open(link))
            assert opened["service"] == service and opened["folder"] == (service == "OneDrive")
            if opened["folder"]:
                assert [k["name"] for k in json.loads(tdrive_mobile.gdrive_children(opened["meta"]["id"]))] == ["notes.pdf"]
            tdrive_mobile.gdrive_import(json.dumps([{"meta": opened["meta"], "state": "all", "children": []}]))
            deadline = time.time() + 20
            while json.loads(tdrive_mobile.gdrive_status())["phase"] in ("scanning", "moving") and time.time() < deadline:
                time.sleep(0.05)
            status = json.loads(tdrive_mobile.gdrive_status())
            assert (status["phase"], status["dest"], status["failed"]) == ("done", service, []), status
            assert read_all(eng, eng.db.resolve_path(path)) == data
    finally:
        eng.shutdown()
        tdrive_mobile._state.pop("links_onedrive", None)
        tdrive_mobile._state.pop("links_icloud", None)
        tdrive_mobile._state.pop("link_service", None)

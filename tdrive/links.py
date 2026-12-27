"""Reads OneDrive and iCloud share links without an account, in the shape GoogleMove and the pick tree expect.

Items are Drive-style dicts: id, name, mimeType (FOLDER for folders) and size. Ids carry everything needed to list or
download the item later. Neither service documents these endpoints; they are the ones the share pages use."""
import asyncio
import base64
import re
import time
import urllib.parse
from typing import AsyncIterator, Optional

import httpx

from .gdrive import FOLDER, GoogleDrive, GoogleError, GoogleItem, PublicDrive, _guess_mime, _safe_name
from .gdrive import resolve_link as _resolve_google

_BROWSER_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/143.0 Safari/537.36"}
_RAW = {"Accept-Encoding": "identity"}
SERVICE_NAMES = {"google": "Google Drive", "onedrive": "OneDrive", "icloud": "iCloud"}
NOT_A_LINK = "Paste a share link from Google Drive, OneDrive or iCloud"


class LinkError(GoogleError):
    pass


def _parse(url: str) -> urllib.parse.ParseResult:
    text = (url or "").strip()
    return urllib.parse.urlparse(text if "://" in text else "https://" + text)


def _under(host: str, *domains: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def link_service(url: str) -> str:
    """"google", "onedrive" or "icloud" for a share link, or ValueError."""
    host = (_parse(url).hostname or "").lower()
    if _under(host, "drive.google.com", "docs.google.com"):
        return "google"
    if _under(host, "1drv.ms", "onedrive.live.com", "sharepoint.com"):
        return "onedrive"
    if _under(host, "icloud.com", "icloud.com.cn"):
        return "icloud"
    raise ValueError(NOT_A_LINK)


class LinkReader(GoogleDrive):
    """Shared plumbing for services read without signing in. walk() comes from GoogleDrive."""

    service = ""
    refused = ""

    def __init__(self, http: Optional[httpx.AsyncClient] = None):
        super().__init__(None, http or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=20), follow_redirects=True,
                                                          headers=_BROWSER_UA))
        self.sizes: dict[str, int] = {}

    @property
    def dest(self) -> str:
        return SERVICE_NAMES[self.service]

    async def _send(self, method: str, url: str, **kw) -> httpx.Response:
        delay = 1.0
        for attempt in range(6):
            try:
                r = await self.http.request(method, url, **kw)
            except httpx.TransportError:
                if attempt == 5:
                    raise
            else:
                if r.status_code != 429 and r.status_code < 500:
                    return r
            await asyncio.sleep(delay)
            delay *= 2
        raise LinkError(f"{self.dest} kept refusing requests. Try again later.")

    async def open(self, url: str) -> dict:
        raise NotImplementedError

    async def _download_url(self, file_id: str) -> str:
        raise NotImplementedError

    async def download(self, file_id: str, piece: int = 1 << 20) -> AsyncIterator[bytes]:
        url = await self._download_url(file_id)
        async with self.http.stream("GET", url, headers=_RAW) as r:
            if r.status_code >= 400:
                raise LinkError(f"{self.dest} refused the download ({r.status_code})")
            if r.headers.get("content-length") and not r.headers.get("content-encoding"):
                self.sizes[file_id] = int(r.headers["content-length"])
            async for data in r.aiter_bytes(piece):
                yield data

    async def trash(self, file_id: str) -> None:
        raise LinkError("Shared links are only copied, never removed")


_BADGER_URL = "https://api-badgerp.svc.ms/v1.0/token"
_BADGER_APP = "5cbed6ac-a083-4e14-b191-b4ba07653de2"
_PERSONAL_HOST = "my.microsoftpersonalcontent.com"


class OneDriveLinks(LinkReader):
    """OneDrive links set to "Anyone with the link", from personal accounts and from schools or workplaces.

    Personal links use the anonymous visitor token of the OneDrive website; school and work links give a visitor cookie
    when the link is opened. Item ids are host|drive id|item id."""

    service = "onedrive"
    refused = ("OneDrive says this link is private, expired or gone. Ask the owner to share it with \"Anyone with the "
               "link\".")

    def __init__(self, http: Optional[httpx.AsyncClient] = None):
        super().__init__(http)
        self._token = ""
        self._expires = 0.0
        self._opened: dict[str, list[str]] = {}

    @staticmethod
    def _share_url(url: str) -> str:
        """The address to look up: new onedrive.live.com addresses hold the original link in ?redeem=."""
        parsed = _parse(url)
        redeem = urllib.parse.parse_qs(parsed.query).get("redeem")
        if redeem and _under((parsed.hostname or "").lower(), "onedrive.live.com"):
            try:
                inner = base64.urlsafe_b64decode(redeem[0] + "=" * (-len(redeem[0]) % 4)).decode()
                if link_service(inner) == "onedrive":
                    return inner
            except ValueError:
                pass
        return parsed.geturl()

    async def _headers(self, host: str, fresh: bool = False) -> dict:
        if host != _PERSONAL_HOST:
            return {"Accept": "application/json"}
        if fresh or time.time() >= self._expires:
            r = await self._send("POST", _BADGER_URL, json={"appId": _BADGER_APP})
            if r.status_code != 200:
                raise LinkError(f"OneDrive didn't let TDrive look at shared links ({r.status_code}). Try again later.")
            self._token = r.json()["token"]
            self._expires = time.time() + 6 * 3600
        return {"Accept": "application/json", "Authorization": f"Badger {self._token}", "Prefer": "autoredeem"}

    async def _lookup(self, host: str, url: str) -> httpx.Response:
        if host != _PERSONAL_HOST:
            await self._send("GET", url)
        share = "u!" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        return await self._send("GET", f"https://{host}/_api/v2.0/shares/{share}/driveitem",
                                headers=await self._headers(host))

    async def _api(self, host: str, url: str) -> dict:
        r = await self._send("GET", url, headers=await self._headers(host))
        if r.status_code in (401, 403) and self._opened.get(host):
            await self._headers(host, fresh=True)
            for opened in self._opened[host]:
                await self._lookup(host, opened)
            r = await self._send("GET", url, headers=await self._headers(host))
        if r.status_code >= 400:
            raise LinkError(self.refused if r.status_code in (401, 403, 404) else f"OneDrive error {r.status_code}")
        return r.json()

    @staticmethod
    def _meta(host: str, item: dict) -> Optional[dict]:
        """None for things with no plain file behind them, such as OneNote notebooks and shortcuts."""
        name = _safe_name(item.get("name", ""))
        drive = (item.get("parentReference") or {}).get("driveId")
        if not drive or item.get("remoteItem") or item.get("package"):
            return None
        meta = {"id": f"{host}|{drive}|{item['id']}", "name": name, "ownedByMe": False}
        if "folder" in item:
            return {**meta, "mimeType": FOLDER}
        if "file" in item:
            mime = (item["file"] or {}).get("mimeType") or _guess_mime(name)
            return {**meta, "mimeType": mime, "size": str(item.get("size", -1))}
        return None

    @staticmethod
    def _item_url(file_id: str) -> tuple[str, str]:
        host, drive, item = file_id.split("|")
        if host != _PERSONAL_HOST and not _under(host, "sharepoint.com"):
            raise LinkError("That is not a OneDrive item")
        quote = urllib.parse.quote
        return host, f"https://{host}/_api/v2.0/drives/{quote(drive, safe='!')}/items/{quote(item, safe='!')}"

    async def open(self, url: str) -> dict:
        url = self._share_url(url)
        host = (_parse(url).hostname or "").lower()
        if not _under(host, "sharepoint.com"):
            host = _PERSONAL_HOST
        r = await self._lookup(host, url)
        if r.status_code >= 400:
            raise LinkError(self.refused)
        meta = self._meta(host, r.json())
        if meta is None:
            raise LinkError("This kind of OneDrive item (for example a OneNote notebook) can't be copied")
        opened = self._opened.setdefault(host, [])
        if url not in opened:
            opened.append(url)
        return meta

    async def children(self, folder_id: str) -> list[dict]:
        host, base = self._item_url(folder_id)
        url: Optional[str] = f"{base}/children"
        out = []
        while url:
            data = await self._api(host, url)
            out += [m for m in (self._meta(host, i) for i in data.get("value", [])) if m]
            url = data.get("@odata.nextLink")
            if url and _parse(url).hostname != host:
                raise LinkError("OneDrive sent an unexpected address for the rest of this folder")
        return sorted(out, key=lambda m: (m["mimeType"] != FOLDER, m["name"].lower()))

    async def _download_url(self, file_id: str) -> str:
        host, base = self._item_url(file_id)
        url = (await self._api(host, base)).get("@content.downloadUrl")
        if not url:
            raise LinkError("The owner has turned off downloads for this file")
        return url


_RESOLVE_URL = "https://ckdatabasews.icloud.com/database/1/com.apple.cloudkit/production/public/records/resolve"
_ALBUM_HOST = "p23-sharedstreams.icloud.com"
_BATCH = 25


class ICloudLinks(LinkReader):
    """iCloud Drive file links and public iCloud shared albums.

    Ids are file:GUID, album:TOKEN and photo:TOKEN:PHOTO GUID:CHECKSUM."""

    service = "icloud"
    refused = ("iCloud says this link is private, expired or gone. Ask the owner to share it with \"Anyone with the "
               "link\".")

    def __init__(self, http: Optional[httpx.AsyncClient] = None):
        super().__init__(http)
        self._hosts: dict[str, str] = {}

    @staticmethod
    def parse(url: str) -> tuple[str, str]:
        parsed = _parse(url)
        m = re.search(r"/iclouddrive/([A-Za-z0-9_-]{10,})", parsed.path)
        if m:
            return "file", m.group(1)
        if "/sharedalbum" in parsed.path:
            m = re.match(r"([A-Za-z0-9]{8,})", parsed.fragment)
            if m:
                return "album", m.group(1)
        if "/photos" in parsed.path:
            raise LinkError("iCloud Photos links can't be read by TDrive. Ask for a Shared Album with Public Website "
                            "turned on, or an iCloud Drive link.")
        raise LinkError("Couldn't find a file or album in that link. Copy an iCloud Drive file link or a Shared Album "
                        "link.")

    async def open(self, url: str) -> dict:
        kind, key = self.parse(url)
        if kind == "file":
            return self._file_meta(key, await self._resolve(key))
        data = (await self._album(key, "webstream", {"streamCtag": None})).json()
        return {"id": f"album:{key}", "name": _safe_name(data.get("streamName") or "Shared album"), "mimeType": FOLDER,
                "ownedByMe": False}

    async def _resolve(self, guid: str) -> dict:
        r = await self._send("POST", _RESOLVE_URL, json={"shortGUIDs": [{"value": guid}]})
        result = (r.json().get("results") or [{}])[0] if r.status_code == 200 else {}
        record = result.get("rootRecord")
        if not record:
            raise LinkError("iCloud needs an Apple sign-in to open this link, so TDrive can't copy it"
                            if result.get("requireAppleLogin") else self.refused)
        if not ((record.get("fields") or {}).get("fileContent") or {}).get("value", {}).get("downloadURL"):
            raise LinkError("TDrive can only copy single files from iCloud Drive links, not folders. Open the link in "
                            "your browser, download the folder there, then upload it to TDrive.")
        return result

    @staticmethod
    def _file_meta(guid: str, result: dict) -> dict:
        def value(fields: dict, key: str):
            return (fields.get(key) or {}).get("value")

        fields = result["rootRecord"]["fields"]
        name = ""
        try:
            name = base64.b64decode(value(fields, "encryptedBasename") or "").decode()
        except ValueError:
            pass
        name = name or value((result.get("share") or {}).get("fields") or {}, "cloudkit.title") or "iCloud file"
        ext = value(fields, "extension")
        if ext and not name.lower().endswith("." + ext.lower()):
            name += "." + ext
        name = _safe_name(name)
        size = value(fields, "size") or fields["fileContent"]["value"].get("size") or -1
        return {"id": f"file:{guid}", "name": name, "mimeType": _guess_mime(name), "size": str(size), "ownedByMe": False}

    async def _album(self, token: str, call: str, body: dict) -> httpx.Response:
        """Albums live on one of many servers; the wrong one answers 330 with the right one's name."""
        for _hop in range(4):
            host = self._hosts.get(token, _ALBUM_HOST)
            r = await self._send("POST", f"https://{host}/{token}/sharedstreams/{call}", json=body)
            if r.status_code != 330:
                break
            moved = str(r.json().get("X-Apple-MMe-Host", "")).lower()
            if not _under(moved, "icloud.com", "icloud.com.cn"):
                break
            self._hosts[token] = moved
        if r.status_code != 200:
            raise LinkError(self.refused)
        return r

    async def _asset_urls(self, token: str, guids: list[str]) -> dict[str, str]:
        data = (await self._album(token, "webasseturls", {"photoGuids": guids})).json()
        out = {}
        for checksum, item in (data.get("items") or {}).items():
            place = (data.get("locations") or {}).get(item["url_location"], {})
            host = (place.get("hosts") or [item["url_location"]])[0]
            out[checksum] = f"https://{host}{item['url_path']}"
        return out

    async def children(self, folder_id: str) -> list[dict]:
        token = folder_id.split(":", 1)[1]
        photos = (await self._album(token, "webstream", {"streamCtag": None})).json().get("photos", [])
        best: list[tuple[str, dict]] = []
        for photo in photos:
            versions = [v for k, v in (photo.get("derivatives") or {}).items()
                        if k != "PosterFrame" and v.get("checksum") and v.get("state", "available") == "available"]
            if versions:
                best.append((photo["photoGuid"], max(versions, key=lambda v: int(v.get("fileSize") or 0))))
        limit = asyncio.Semaphore(5)

        async def lookup(guids: list[str]) -> dict[str, str]:
            async with limit:
                return await self._asset_urls(token, guids)

        urls: dict[str, str] = {}
        for found in await asyncio.gather(*(lookup([g for g, _ in best[i:i + _BATCH]])
                                            for i in range(0, len(best), _BATCH))):
            urls.update(found)
        out = []
        for guid, version in best:
            url = urls.get(version["checksum"])
            if not url:
                continue
            name = _safe_name(urllib.parse.unquote_plus(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1]))
            out.append({"id": f"photo:{token}:{guid}:{version['checksum']}", "name": name,
                        "mimeType": _guess_mime(name), "size": str(version.get("fileSize") or -1), "ownedByMe": False})
        return out

    async def _download_url(self, file_id: str) -> str:
        kind, rest = file_id.split(":", 1)
        if kind == "file":
            result = await self._resolve(rest)
            name = self._file_meta(rest, result)["name"]
            url = result["rootRecord"]["fields"]["fileContent"]["value"]["downloadURL"]
            return url.replace("${f}", urllib.parse.quote(name, safe=""))
        token, guid, checksum = rest.split(":")
        url = (await self._asset_urls(token, [guid])).get(checksum)
        if not url:
            raise LinkError("This photo is no longer in the shared album")
        return url


def make_reader(service: str) -> GoogleDrive:
    """Call on the engine's event loop, where the reader's connections will live."""
    return {"google": PublicDrive, "onedrive": OneDriveLinks, "icloud": ICloudLinks}[service]()


async def resolve_link(reader: GoogleDrive, url: str) -> tuple[list[tuple[str, str]], list[GoogleItem], str, dict]:
    """GoogleMove sources, files, the name and the metadata behind a share link, whichever service it is from."""
    if not isinstance(reader, LinkReader):
        return await _resolve_google(reader, url)
    meta = await reader.open(url.strip())
    if meta["mimeType"] == FOLDER:
        return [(meta["id"], meta["name"])], [], meta["name"], meta
    return [], [GoogleItem(meta["id"], meta["name"], meta["mimeType"], int(meta["size"]), "", False, "")], meta["name"], meta

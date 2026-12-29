# SPDX-License-Identifier: MIT
"""Resolve public file shares and stream originals into the download queue."""

import base64
import re
from email.message import Message
from itertools import count
from pathlib import Path
from threading import Event
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from defusedxml import ElementTree
from pathvalidate import sanitize_filename

from . import mega_backend

_LINKS = {
    "mediafire.com": "a#downloadButton",
    "sendspace.com": "a#download_button",
    "upload.ee": "a#d_l",
    "1fichier.com": "a.ok.btn-orange",
}
# Public file pages reviewed against pyLoad 0348cbc. Media stays with yt-dlp.
_PUBLIC_PAGES = frozenset(
    [
        "hotlink.cc",
        "remixshare.com",
        "180upload.com",
        "clicknupload.com",
        "clicknupload.org",
        "clicknupload.cc",
        "clicknupload.to",
        "clicknupload.me",
        "clicknupload.link",
        "clicknupload.club",
        "clicknupload.click",
        "clicknupload.red",
        "cosmobox.org",
        "cramit.in",
        "dailyuploads.net",
        "ddl.to",
        "ddownload.com",
        "downup.space",
        "drop.download",
        "easybytez.com",
        "exashare.com",
        "file.al",
        "filefox.cc",
        "filejoker.net",
        "fileom.com",
        "fileq.net",
        "filerice.com",
        "filerio.in",
        "filerio.com",
        "file-upload.com",
        "fireget.com",
        "fistfast.net",
        "hugefiles.net",
        "junocloud.me",
        "katfile.com",
        "katfile.cloud",
        "katfile.online",
        "mexa.sh",
        "mexashare.com",
        "movreel.com",
        "mp4upload.com",
        "nippyshare.com",
        "nosupload.com",
        "novafile.com",
        "novafile.org",
        "rapidfileshare.net",
        "rarefile.net",
        "safesharing.eu",
        "secureupload.eu",
        "streamcloud.eu",
        "suprafiles.me",
        "sfiles.org",
        "tusfiles.net",
        "tusfiles.com",
        "uploadrocket.net",
        "uploadship.com",
        "userscloud.com",
        "userupload.net",
        "vidplay.net",
        "worldbytez.com",
        "ani-stream.com",
        "backin.net",
        "cloudshares.net",
        "cloudsix.me",
        "eyesfile.ca",
        "file4safe.com",
        "fileband.com",
        "filedwon.com",
        "fileparadox.in",
        "filevice.com",
        "hostingbulk.com",
        "junkyvideo.com",
        "ravishare.com",
        "salefiles.com",
        "sendmyway.com",
        "sharebeast.com",
        "sharesix.com",
        "thefile.me",
        "verzend.be",
        "xvidstage.com",
        "101shared.com",
        "4upfiles.com",
        "filemaze.ws",
        "filenuke.com",
        "linkzhost.com",
        "mightyupload.com",
        "rockdizfile.com",
        "sharerepo.com",
        "shareswift.com",
        "uploadbaz.com",
        "uploadc.com",
        "vidbull.com",
        "zalaa.com",
        "zomgupload.com",
        "androidfilehost.com",
        "2shared.com",
        "4shared.com",
        "4shared-china.com",
        "data.hu",
        "d-h.st",
        "fileshark.pl",
        "filefactory.com",
        "file-upload.net",
        "filepup.net",
        "fuckingfast.co",
        "gamefront.com",
        "hitfile.net",
        "hil.to",
        "letsupload.co",
        "letsupload.cc",
        "rapidgator.net",
        "rapidgator.asia",
        "rg.to",
        "shareplace.org",
        "shareplace.com",
        "solidfiles.com",
        "unibytes.com",
        "upstore.net",
        "upsto.re",
        "alfafile.net",
        "anonfiles.com",
        "anonfile.com",
        "basketbuild.com",
        "bayfiles.com",
        "cloudzilla.to",
        "czshare.com",
        "sdilej.cz",
        "darkibox.com",
        "dataport.cz",
        "datoid.cz",
        "datoid.sk",
        "datoid.pl",
        "depositfiles.com",
        "dfiles.eu",
        "dfiles.ru",
        "dl.free.fr",
        "easyupload.io",
        "edisk.cz",
        "euroshare.eu",
        "extmatrix.com",
        "fastshare.cz",
        "fastshare.cloud",
        "fikper.com",
        "filestore.to",
        "fileboom.me",
        "fboom.me",
        "filecloud.io",
        "ifile.it",
        "mihd.net",
        "filer.net",
        "files.mail.ru",
        "flyfiles.net",
        "fshare.vn",
        "gigapeta.com",
        "goo.im",
        "hellshare.cz",
        "hostuje.net",
        "ifolder.ru",
        "ironfiles.net",
        "jumbofiles.com",
        "keep2share.cc",
        "keep2s.cc",
        "k2s.cc",
        "kingfiles.net",
        "load.to",
        "megarapid.cz",
        "sharerapid.cz",
        "megadysk.pl",
        "megashares.com",
        "megaup.net",
        "mystore.to",
        "narod.ru",
        "nitrobit.net",
        "nitroflare.com",
        "nitro.download",
        "nofile.io",
        "oboom.io",
        "promptfile.com",
        "quickshare.cz",
        "rapidu.net",
        "rghost.net",
        "rghost.ru",
        "sendit.cloud",
        "share4web.com",
        "sizedrive.com",
        "speedyshare.com",
        "speedy.sh",
        "tenlua.vn",
        "turbobit.net",
        "trbbt.net",
        "turbo.to",
        "turbo.cc",
        "turb.pw",
        "trbt.cc",
        "uloz.to",
        "ulozto.cz",
        "ulozto.sk",
        "ulozto.net",
        "ulozisko.sk",
        "upfile.vn",
        "uplea.com",
        "uploadgig.com",
        "uptobox.com",
        "uptobox.eu",
        "uptobox.link",
        "wrzuc.to",
        "yourfiles.to",
    ]
)
_HOSTS = {
    "webshare.cz",
    "en.webshare.cz",
    *_PUBLIC_PAGES,
    "mega.nz",
    "mega.co.nz",
    "mega.io",
    "pixeldrain.com",
    "pixeldrain.net",
    "dropbox.com",
    "drive.google.com",
    "disk.yandex.ru",
    "disk.yandex.com",
    "yadi.sk",
    "1drv.ms",
    "onedrive.live.com",
    "krakenfiles.com",
    "buzzheavier.com",
    "wetransfer.com",
    "we.tl",
    "swisstransfer.com",
    "send.cm",
    "tmpsend.com",
    "files.catbox.moe",
    "litter.catbox.moe",
    "file.io",
    "workupload.com",
    "u.pcloud.link",
    "e.pcloud.link",
    "my.pcloud.com",
    "filebin.net",
    "transfer.sh",
    "dl.dropboxusercontent.com",
    *_LINKS,
}


def _host(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _get(session, url, **kwargs):
    response = session.get(url, timeout=30, **kwargs)
    response.raise_for_status()
    return response


def _mediafire_folder(key, title):
    pending = [(key, [])]
    seen = set()
    items = []
    with requests.Session() as session:
        while pending:
            folder, parents = pending.pop()
            if folder in seen:
                continue
            seen.add(folder)
            for kind in ("files", "folders"):
                for page in count(1):
                    result = _get(
                        session,
                        "https://www.mediafire.com/api/1.4/folder/get_content.php",
                        params={
                            "folder_key": folder,
                            "content_type": kind,
                            "chunk": page,
                            "response_format": "json",
                        },
                    ).json()["response"]
                    if "folder_content" not in result:
                        raise ValueError(
                            result.get("message", "MediaFire folder unavailable.")
                        )
                    content = result["folder_content"]
                    for entry in content.get(kind, []):
                        if kind == "folders":
                            pending.append(
                                (entry["folderkey"], [*parents, entry["name"]])
                            )
                        else:
                            items.append(
                                {
                                    "title": entry["filename"],
                                    "folders": parents,
                                    "size": int(entry["size"]),
                                    "url": "https://www.mediafire.com/file/"
                                    + entry["quickkey"],
                                }
                            )
                    if content.get("more_chunks") != "yes":
                        break
    return items, title


def _opendrive_folder(session, root):
    pending = [(root, [])]
    seen = set()
    items = []
    while pending:
        ident, folders = pending.pop()
        if ident in seen:
            continue
        seen.add(ident)
        page = _get(session, f"https://od.lk/fl/{ident}")
        token = BeautifulSoup(page.content, "html.parser").select_one(
            "[data-csrftoken]"
        )
        if not token:
            raise ValueError("OpenDrive folder unavailable or private.")
        offset = 0
        previous = set()
        while True:
            response = session.post(
                "https://od.lk/ajax",
                timeout=30,
                headers={
                    "Origin": "https://od.lk",
                    "Referer": page.url,
                    "X-Ajax-CSRF-Token": token["data-csrftoken"],
                },
                data={
                    "action": "files.load-folder-content",
                    "folder_id": ident,
                    "with_breadcrumbs": 1,
                    "last_request_time": 0,
                    "public": 1,
                    "offset": offset,
                    "order_by": "name",
                    "order_type": "asc",
                },
            )
            response.raise_for_status()
            data = response.json()
            if data.get("error") or "Name" not in data:
                raise ValueError("OpenDrive could not list this public folder.")
            if ident == root:
                title = data["Name"]
            files = data.get("Files") or []
            children = data.get("Folders") or []
            for child in children:
                child_id = (
                    child.get("FolderID")
                    or urlsplit(child["Link"]).path.rstrip("/").split("/")[-1]
                )
                if not re.fullmatch(r"[A-Za-z0-9_-]+", child_id):
                    raise ValueError("Invalid OpenDrive subfolder link.")
                pending.append((child_id, [*folders, child["Name"]]))
            count_before = len(previous)
            for entry in files:
                link = entry.get("DownloadLink")
                if (
                    not link
                    or not _is_opendrive(_host(link))
                    or urlsplit(link).scheme not in ("http", "https")
                ):
                    raise ValueError("OpenDrive did not provide a public file link.")
                if link not in previous:
                    previous.add(link)
                    items.append(
                        {
                            "title": entry["Name"],
                            "url": link,
                            "size": int(entry["Size"]),
                            "folders": folders,
                        }
                    )
            if len(previous) >= int(data.get("TotalFiles") or 0):
                break
            if len(previous) == count_before:
                raise ValueError("OpenDrive returned an incomplete folder listing.")
            offset += len(files)
    return items, title


def _is_opendrive(host):
    return host in ("od.lk", "opendrive.com") or host.endswith(
        (".od.lk", ".opendrive.com")
    )


def _opendrive(parts):
    path = parts.path.rstrip("/")
    if path in ("/files", "/folders") and parts.query:
        path += "/" + parts.query.split("&")[0]
    match = re.fullmatch(
        r"/(fl|s|folders|f|files|d|download)/([A-Za-z0-9_-]+)(/.*)?", path
    )
    if not match:
        return None
    kind, ident, tail = match.groups()
    if kind == "d" or (kind == "files" and tail):
        title = unquote(path.split("/")[-1])
        return [{"title": title, "url": parts.geturl()}], title
    with requests.Session() as session:
        if kind in ("fl", "s", "folders"):
            return _opendrive_folder(session, ident)
        page = _get(session, f"https://od.lk/f/{ident}")
        soup = BeautifulSoup(page.content, "html.parser")
        button = soup.select_one(
            'a[href^="/download/"], a[aria-label="Download"][href]'
        )
        if not button:
            raise ValueError("OpenDrive file unavailable or private.")
        url = urljoin(page.url, button["href"])
        if not _is_opendrive(_host(url)):
            raise ValueError("Unexpected OpenDrive download address.")
        heading = soup.select_one("h3") or soup.title
        title = (
            heading.get_text(strip=True).removesuffix(" - OpenDrive")
            if heading
            else ident
        )
        return [{"title": title, "url": url}], title


def _icerbox_id(path):
    match = re.fullmatch(r"/([a-zA-Z0-9]{8})(?:/[^/]*)?", path)
    return match[1] if match else None


def _icerbox_file(session, ident, item, cancel_event):
    api = "https://icerbox.com/api/v1/"
    session.headers["Referer"] = f"https://icerbox.com/{ident}"
    metadata = session.get(api + "file", params={"id": ident}, timeout=30)
    if metadata.status_code == 404:
        raise ValueError("IcerBox file not found.")
    metadata.raise_for_status()
    info = metadata.json().get("data") or {}
    if info.get("id") != ident or info.get("status") != "active":
        raise ValueError("This IcerBox file is no longer available.")
    if not info.get("free_available"):
        raise ValueError("IcerBox requires premium access for this file.")
    item["title"] = info.get("name") or item["title"]

    def free_step(step):
        response = session.post(
            api + f"dl/free/step{step}", json={"file": ident}, timeout=30
        )
        if response.status_code == 429:
            raise ValueError("IcerBox free download limit reached. Try again later.")
        response.raise_for_status()
        data = response.json()
        if data.get("recaptcha_public"):
            raise ValueError("IcerBox requires a CAPTCHA. Open the link in a browser.")
        return data

    wait = int(free_step(1).get("wait", -1))
    if not 0 <= wait <= 300:
        raise ValueError("IcerBox free download limit reached. Try again later.")
    if (cancel_event or Event()).wait(wait + 1):
        raise InterruptedError("Download cancelled.")
    target = free_step(2).get("url") or ""
    parts = urlsplit(target)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("IcerBox did not provide a free download link.")
    return target


def inspect_url(url, *, direct=False):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = _host(url)
    if _is_opendrive(host) and (share := _opendrive(parts)):
        return share
    path = parts.path.rstrip("/")
    if host == "icerbox.com" and _icerbox_id(path):
        title = unquote(path.split("/")[-1])
        return [{"title": title, "url": url}], title
    if (
        not direct
        and host not in _HOSTS
        and not (
            host == "github.com"
            and "/releases/download/" in path
            or host == "huggingface.co"
            and "/resolve/" in path
            or host == "sourceforge.net"
            and "/files/" in path
            or path.lower().endswith(
                (".zip", ".7z", ".rar", ".tar", ".gz", ".xz", ".bz2", ".iso")
            )
        )
    ):
        return None
    if host in ("mega.nz", "mega.co.nz", "mega.io"):
        return mega_backend.inspect_url(url)
    ident = path.split("/")[-1]
    if host == "mediafire.com" and path.startswith("/folder/"):
        return _mediafire_folder(path.split("/")[2], unquote(ident))
    if host == "filebin.net" and path.count("/") == 1:
        with requests.Session() as session:
            data = _get(session, url, headers={"Accept": "application/json"}).json()
        return [
            {
                "title": f["filename"],
                "url": url.rstrip("/") + "/" + quote(f["filename"], safe=""),
            }
            for f in data["files"]
        ], ident
    if host in ("pixeldrain.com", "pixeldrain.net") and path.startswith(
        ("/l/", "/api/list/")
    ):
        with requests.Session() as session:
            data = _get(session, f"https://{host}/api/list/{ident}").json()
        return [
            {"title": f["name"], "url": f"https://{host}/u/{f['id']}"}
            for f in data["files"]
        ], data.get("title") or ident
    if host == "swisstransfer.com":
        with requests.Session() as session:
            data = _get(
                session, f"https://www.swisstransfer.com/api/links/{ident}"
            ).json()["data"]
        return [
            {
                "title": f["fileName"],
                "url": url,
                "file_id": f["UUID"],
                "container": data["containerUUID"],
                "server": data["downloadHost"],
            }
            for f in data["container"]["files"]
        ], data["container"].get("message") or ident
    title = unquote(ident) or host
    if (host == "mediafire.com" and path.endswith("/file")) or (
        host == "sourceforge.net" and path.endswith("/download")
    ):
        title = unquote(path.split("/")[-2])
    return [{"title": title, "url": url}], title


def _public_file(session, url, cancel_event):
    """Follow public file controls only. Never execute page scripts."""
    host = _host(url)
    page = _get(session, url, stream=True)
    for step in range(3):
        try:
            page.raise_for_status()
        except requests.HTTPError:
            page.close()
            raise
        if (
            "html" not in page.headers.get("Content-Type", "text/html").lower()
            and "json" not in page.headers.get("Content-Type", "").lower()
        ):
            return page
        with page:
            soup = BeautifulSoup(page.content, "html.parser")
            text = page.text
        session.headers["Referer"] = page.url or url
        for link in soup.select("a[href]"):
            target = urljoin(page.url or url, link["href"])
            if re.fullmatch(
                r"(?:fs|s|srv|cdn-?)\d+\." + re.escape(host), _host(target)
            ):
                return target
            if host == "userscloud.com" and _host(target).endswith(".usercdn.com"):
                return target
        if soup.select_one(".g-recaptcha, .h-captcha, .cf-turnstile, input[name=code]"):
            raise ValueError(f"{host} requires a CAPTCHA.")
        timer = soup.select_one(".seconds b, #countdown_str span, #countdown, #seconds")
        duration = (
            re.search(r"\d+", timer.get_text())
            if timer
            else re.search(r"(?<=estimated_time = )\d+", text)
        )
        if duration:
            seconds = int(duration[0])
            if seconds > 300:
                raise ValueError(f"{host} transfer limit reached. Try again later.")
            if cancel_event.wait(seconds + 1):
                raise InterruptedError("Download cancelled.")
        link = soup.select_one(
            "a[download][href], a#downloadbtn, a#downloadButton, a#direct_link, a#dlink, a.big_button, a.select, a.btn-info.center-block, "
            "a[href*='/file_download/'], a[href*='?download_token='], a[href*='/files/'][href*='easybytez'], "
            "a.btn-download, a.btn-free, a.btn-upload-free, .download_box_button a, "
            "a[title=download], a[href*='/download/redirect/'], a[href*='/cgi-bin/dl.cgi/'], "
            "a[href*='filefactory.com/get'], a[href*='shareplace.org/'][href*='?pt='], "
            "a[href*='cdn-'][href*='letsupload.'], input[name=d3link]"
        )
        if (
            link
            and (value := link.get("href") or link.get("value"))
            and not value.startswith(("#", "javascript:"))
        ):
            return urljoin(page.url or url, value)
        if host == "nofile.io" and (
            button := soup.select_one("[data-url*='.nofilecdn.io/']")
        ):
            return button["data-url"]
        if host in (
            "fileom.com",
            "remixshare.com",
            "mexa.sh",
            "mexashare.com",
            "megaup.net",
        ) or host.startswith("clicknupload."):
            match = re.search(
                r"""(?:var (?:url2|uri)\s*=|document\.location\s*=|window\.(?:open|location\.replace)\()\s*["'](https?://[^"']+)""",
                text,
            )
            if match:
                return match[1]
        if host == "androidfilehost.com" and (fid := soup.select_one("input#fid")):
            mirrors = session.post(
                "https://androidfilehost.com/libs/otf/mirrors.otf.php",
                headers={"X-MOD-SBB-CTYPE": "xhr"},
                data={
                    "action": "getdownloadmirrors",
                    "submit": "submit",
                    "fid": fid["value"],
                },
                timeout=30,
            )
            mirrors.raise_for_status()
            return mirrors.json()["MIRRORS"][0]["url"]
        embedded = re.search(
            r"""(?:["']?downloadUrl["']?\s*[:=]|product_download_url\s*=)\s*["'](https?://[^"']+)""",
            text.replace(r"\/", "/"),
        )
        if embedded:
            return embedded[1]
        if host in (
            "2shared.com",
            "fuckingfast.co",
            "rapidgator.net",
            "rg.to",
            "rapidgator.asia",
        ):
            match = re.search(
                r"""(?:window\.open\(|window\.location\s*=|return\s+)\s*["'](https?://[^"']+)""",
                text,
            )
            if match and _host(match[1]).split(".")[-2:] == host.split(".")[-2:]:
                return match[1]
        control = soup.select_one(
            "form input[name=op][value=download1], form input[name=op][value=download2]"
        )
        if not control or step == 2:
            break
        form = control.find_parent("form")
        action = urljoin(page.url or url, form.get("action") or "")
        if _host(action) != host or urlsplit(action).scheme not in ("https", "http"):
            break
        fields = {
            field["name"]: field.get("value", "")
            for field in form.select("input[name]")
            if field.get("type") in ("hidden", "submit")
            and field["name"] != "method_premium"
        }
        if fields.get("op") not in ("download1", "download2"):
            break
        page = session.post(action, data=fields, stream=True, timeout=30)
    raise ValueError(
        f"{host} offered no public file. Check availability, quota or sign-in requirements."
    )


def _resolve(session, item, cancel_event=None):
    if "handle" in item:
        return mega_backend.file_url(item)
    url = item["url"]
    host = _host(url)
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    path = parts.path.rstrip("/")
    ident = path.split("/")[-1]
    if host == "icerbox.com" and (file_id := _icerbox_id(path)):
        return _icerbox_file(session, file_id, item, cancel_event)
    if host in _PUBLIC_PAGES:
        return _public_file(session, url, cancel_event)
    if host in ("webshare.cz", "en.webshare.cz"):
        match = re.search(r"/file/([\w-]+)", url)
        if match:
            response = session.post(
                "https://webshare.cz/api/file_link/",
                data={"ident": match[1]},
                timeout=30,
            )
            response.raise_for_status()
            link = ElementTree.fromstring(response.content).findtext("link")
            if link:
                return link
        raise ValueError("Webshare file unavailable.")
    if host in ("dropbox.com", "onedrive.live.com", "1drv.ms"):
        query.pop("raw", None)
        query["dl" if host == "dropbox.com" else "download"] = ["1"]
        return parts._replace(query=urlencode(query, doseq=True)).geturl()
    if host in ("pixeldrain.com", "pixeldrain.net") and path.startswith("/u/"):
        return f"https://{host}/api/file/{ident}?download"
    if host == "drive.google.com":
        match = re.search(r"/d/([\w-]+)", path)
        file_id = match[1] if match else query.get("id", [""])[0]
        if not file_id:
            raise ValueError("Use a public Google Drive file link.")
        params = {"id": file_id, "export": "download"}
        if "resourcekey" in query:
            params["resourcekey"] = query["resourcekey"][0]
        return "https://drive.usercontent.google.com/download?" + urlencode(params)
    if host in ("disk.yandex.ru", "disk.yandex.com", "yadi.sk"):
        return _get(
            session,
            "https://cloud-api.yandex.net/v1/disk/public/resources/download",
            params={"public_key": url},
        ).json()["href"]
    if host == "sourceforge.net" and "/files/" in path:
        return parts._replace(
            path=path.removesuffix("/download") + "/download"
        ).geturl()
    if host in ("u.pcloud.link", "e.pcloud.link", "my.pcloud.com"):
        code = query.get("code") or parse_qs(parts.fragment).get("code")
        if not code:
            raise ValueError("Use a public pCloud file link with a share code.")
        region = "eapi" if host == "e.pcloud.link" else "api"
        data = _get(
            session,
            f"https://{region}.pcloud.com/getpublinkdownload",
            params={"code": code[0]},
        ).json()
        if not data.get("hosts"):
            raise ValueError(data.get("error", "pCloud file unavailable."))
        return "https://" + data["hosts"][0] + data["path"]
    if host == "workupload.com":
        _get(session, url)
        kind, code = path.split("/")[-2:]
        return _get(
            session, f"https://workupload.com/api/{kind}/getDownloadServer/{code}"
        ).json()["data"]["url"]
    if host == "tmpsend.com":
        code = urlencode({"d": query.get("d", [ident])[0]})
        session.headers["Referer"] = "https://tmpsend.com/thank-you?" + code
        return "https://tmpsend.com/download?" + code
    if host == "swisstransfer.com":
        response = session.post(
            "https://www.swisstransfer.com/api/generateDownloadToken",
            json={
                "containerUUID": item["container"],
                "fileUUID": item["file_id"],
                "password": "",
            },
            timeout=30,
        )
        response.raise_for_status()
        return (
            f"https://{item['server']}/api/download/{ident}/{item['file_id']}?"
            + urlencode({"token": response.text.strip().strip('"')})
        )
    if host in ("we.tl", "wetransfer.com"):
        path = urlsplit(_get(session, url).url).path.rstrip("/")
        transfer, code = path.split("/")[-2:]
        response = session.post(
            f"https://wetransfer.com/api/v4/transfers/{transfer}/download",
            json={"security_hash": code, "intent": "entire_transfer"},
            timeout=30,
        )
        response.raise_for_status()
        return response.json()["direct_link"]
    if host == "buzzheavier.com":
        page = url.removesuffix("/download")
        with _get(
            session,
            page + "/download",
            stream=True,
            headers={
                "HX-Request": "true",
                "HX-Current-URL": page,
                "Referer": page,
            },
        ) as response:
            return urljoin(page, response.headers["HX-Redirect"])
    if host in _LINKS or host in ("krakenfiles.com", "send.cm"):
        if host == "1fichier.com":
            response = session.post(url, timeout=30)
            response.raise_for_status()
        else:
            response = _get(session, url)
        soup = BeautifulSoup(response.content, "html.parser")
        session.headers["Referer"] = url
        if host == "krakenfiles.com":
            form = soup.select_one("form#dl-form")
            token = soup.select_one("#dl-token")
            if form and token:
                result = session.post(
                    urljoin(url, form["action"]),
                    timeout=30,
                    data={"token": token["value"]},
                )
                result.raise_for_status()
                return result.json()["url"]
        elif host == "send.cm":
            field = soup.select_one("input[name=id]")
            if field:
                result = session.post(
                    "https://send.cm/",
                    timeout=30,
                    allow_redirects=False,
                    data={"op": "download2", "id": field["value"]},
                )
                return result.headers["Location"]
        else:
            link = soup.select_one(_LINKS[host])
            if link and link.get("data-scrambled-url"):
                return base64.b64decode(link["data-scrambled-url"] + "==").decode()
            if link and link.get("href"):
                return urljoin(url, link["href"])
        raise ValueError(f"{host} did not offer a public download.")
    return url


def _open_file(session, url):
    if isinstance(url, requests.Response):
        return url
    response = _get(session, url, stream=True)
    if "text/html" not in response.headers.get("Content-Type", "").lower():
        return response
    with response:
        if _host(url) == "drive.usercontent.google.com":
            form = BeautifulSoup(response.content, "html.parser").select_one(
                "form#download-form"
            )
            if form:
                fields = {
                    field["name"]: field.get("value", "")
                    for field in form.select("input[name]")
                }
                return _get(
                    session,
                    "https://drive.usercontent.google.com/download",
                    params=fields,
                    stream=True,
                )
        raise ValueError(
            "Host returned a web page. Check link permissions or transfer limits."
        )


def download(item, directory, progress_cb, cancel_event):
    with requests.Session() as session:
        session.headers["Accept-Encoding"] = "identity"
        url = _resolve(session, item, cancel_event)
        with _open_file(session, url) as response:
            if "text/html" in response.headers.get("Content-Type", "").lower():
                raise ValueError(
                    "Host returned a web page. Check link permissions or transfer limits."
                )
            info = Message()
            info["Content-Disposition"] = response.headers.get(
                "Content-Disposition", ""
            )
            mega = "handle" in item
            name = item["title"] if mega else info.get_filename() or item["title"]
            name = (
                sanitize_filename(name, platform="universal", max_len=200) or "download"
            )
            if name in (".", ".."):
                raise ValueError("Invalid file name.")
            base = Path(directory)
            for folder in item.get("folders", []):
                component = sanitize_filename(folder, platform="universal", max_len=100)
                if not component or component in (".", ".."):
                    raise ValueError("Invalid folder name.")
                base = base / component
                if not base.resolve().is_relative_to(Path(directory).resolve()):
                    raise ValueError("File outside download directory.")
            base.mkdir(parents=True, exist_ok=True)
            path = base / name
            for index in count(1):
                try:
                    output = path.open("xb")
                    break
                except FileExistsError:
                    path = base / f"{Path(name).stem} ({index}){Path(name).suffix}"
            try:
                with output:
                    total = (
                        item["size"]
                        if mega
                        else int(response.headers.get("Content-Length", 0))
                    )
                    chunks = (
                        mega_backend.decrypt(response, item)
                        if mega
                        else response.iter_content(131072)
                    )
                    for chunk in chunks:
                        if cancel_event.is_set():
                            raise InterruptedError("Download cancelled.")
                        output.write(chunk)
                        progress_cb(output.tell(), total)
                    if (
                        total
                        and output.tell() != total
                        and not response.headers.get("Content-Encoding")
                    ):
                        raise ValueError("Incomplete file download.")
                return path
            except BaseException:
                path.unlink(missing_ok=True)
                raise

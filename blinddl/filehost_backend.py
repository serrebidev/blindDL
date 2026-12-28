# SPDX-License-Identifier: MIT
"""Resolve public file shares and stream originals into the download queue."""

import base64
import re
from email.message import Message
from itertools import count
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from pathvalidate import sanitize_filename

from . import mega_backend

_LINKS = {
    "mediafire.com": "a#downloadButton",
    "sendspace.com": "a#download_button",
    "upload.ee": "a#d_l",
    "1fichier.com": "a.ok.btn-orange",
}
_HOSTS = {
    "hotlink.cc",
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


def inspect_url(url, *, direct=False):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = _host(url)
    path = parts.path.rstrip("/")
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


def _hotlink(session, url, cancel_event):
    page = _get(session, url)
    for step in range(3):
        soup = BeautifulSoup(page.content, "html.parser")
        for link in soup.select("a[href]"):
            target = urljoin(url, link["href"])
            if re.fullmatch(r"fs[0-9]+\.hotlink\.cc", _host(target)):
                return target
        if soup.select_one(".g-recaptcha, .h-captcha, .cf-turnstile, input[name=code]"):
            raise ValueError("HotLink requires a CAPTCHA.")
        form = soup.select_one('form[name="F1"], form#F1')
        if not form or step == 2:
            break
        fields = {
            field["name"]: field.get("value", "")
            for field in form.select("input[name]")
            if field.get("type") in ("hidden", "submit")
            and field["name"] != "method_premium"
        }
        if fields.get("op") not in ("download1", "download2"):
            break
        timer = soup.select_one(".seconds b, #countdown_str span")
        if timer:
            seconds = int(timer.get_text(strip=True))
            if not 0 <= seconds <= 300:
                raise ValueError("HotLink transfer limit reached. Try again later.")
            if cancel_event.wait(seconds + 1):
                raise InterruptedError("Download cancelled.")
        page = session.post(url, data=fields, headers={"Referer": url}, timeout=30)
        page.raise_for_status()
    raise ValueError(
        "HotLink offered no free download. Check availability, quota or premium requirements."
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
    if host == "hotlink.cc":
        return _hotlink(session, url, cancel_event)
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

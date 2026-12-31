# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""The Last Shelf: book links resolved through its public catalog.

The Last Shelf (thelastshelf.org) hosts no books itself. Its catalog --
the same one its website and its own app read -- says which public
torrent holds a book, and inside that torrent the book is one file,
named with the book's MD5 code. A book link is the site's search page
with the book open: thelastshelf.org/search/#b=<md5>. Resolving one
asks the catalog for the book, picks a torrent that holds it as a
loose file, and queues that torrent with the code attached; the
torrent engine then downloads only the file carrying the code (see
torrent_engine._select_file).

Two limits are the site's, not blindDL's. The catalog's search sits
behind a human check that runs in a browser, so blindDL cannot search
The Last Shelf; only links can be pasted. And a book that exists only
inside a bundle torrent -- one big tar holding thousands of books --
cannot be taken out of the bundle by the engine; The Last Shelf's own
app does that with its piece engine, and blindDL says so rather than
queueing hundreds of gigabytes.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

import requests

from . import torrent_backend

SOURCE = "The Last Shelf"
CATALOG = "https://catalog.thelastshelf.org"
HTTP_TIMEOUT_S = 25

_MD5_RE = re.compile(r"[0-9a-f]{32}")
_BTIH_RE = re.compile(r"[0-9a-f]{40}")


def _host(url):
    return (urlsplit(str(url or "")).hostname or "").removeprefix("www.")


def is_lastshelf_url(url):
    """Whether *url* belongs to The Last Shelf, book link or not."""
    return _host(url) == "thelastshelf.org"


def book_md5(url):
    """The book code a Last Shelf link carries, or "" when it names none.

    The site keeps the code in the address after the #, as b=<md5>; a
    pasted link may also carry it in the ordinary query string.
    """
    parts = urlsplit(str(url or ""))
    for chunk in (parts.fragment, parts.query):
        for value in parse_qs(chunk).get("b") or []:
            code = value.strip().lower()
            if _MD5_RE.fullmatch(code):
                return code
    return ""


def _book(md5, timeout):
    """One book's catalog entry, or a ValueError saying what went wrong."""
    try:
        response = requests.get(
            f"{CATALOG}/api/book/{md5}",
            timeout=timeout,
            headers={"User-Agent": "blindDL"},
        )
    except requests.RequestException as exc:
        raise ValueError(
            "The Last Shelf catalog did not answer. "
            "Check your connection and try again."
        ) from exc
    if response.status_code == 404:
        raise ValueError(
            "The Last Shelf has no book with that code. The link may "
            "be wrong, or the book may have been removed."
        )
    try:
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise ValueError(
            "The Last Shelf catalog did not answer. "
            "Check your connection and try again."
        ) from exc
    if not isinstance(data, dict) or data.get("error"):
        raise ValueError(
            "The Last Shelf has no book with that code. The link may "
            "be wrong, or the book may have been removed."
        )
    return data


def _loose_torrent(book):
    """The torrent to take the book from: loose files only, best seeded.

    Returns (entry, btih, magnet). Obsolete torrents and ones whose
    magnet does not match their hash are skipped, the same check The
    Last Shelf's own app makes before trusting a plan.
    """
    loose = []
    bundled = False
    for entry in book.get("torrents") or []:
        if not isinstance(entry, dict) or entry.get("obsoleto"):
            continue
        btih = str(entry.get("btih") or "").strip().lower()
        magnet = str(entry.get("magnet") or "").strip()
        if not _BTIH_RE.fullmatch(btih) or not magnet.startswith("magnet:?"):
            continue
        if torrent_backend.infohash_from_magnet(magnet) != btih:
            continue
        if entry.get("contenedor"):
            bundled = True
            continue
        loose.append((entry, btih, magnet))
    if not loose:
        if bundled:
            raise ValueError(
                "This book only exists inside a bundle torrent, one "
                "big archive holding thousands of books. blindDL "
                "cannot take a single book out of a bundle yet; "
                "The Last Shelf's own app can."
            )
        raise ValueError(
            "The Last Shelf knows this book, but no torrent holds "
            "it, so there is nothing to download."
        )

    def rank(candidate):
        entry = candidate[0]
        seeders = entry.get("seeders")
        size = entry.get("tamano")
        return (
            seeders if isinstance(seeders, int) else -1,
            -(size if isinstance(size, int) else 0),
        )

    return max(loose, key=rank)


def resolve_uri(url, timeout=HTTP_TIMEOUT_S):
    """Resolve one Last Shelf book link to a single torrent queue row.

    The row is shaped like any other torrent result, with the book's
    code in file_md5: that is what tells the torrent engine which one
    file in the torrent is the book.
    """
    md5 = book_md5(url)
    if not md5:
        raise ValueError(
            "That link does not name a book. On The Last Shelf, open "
            "the book first and paste the address then; it ends in "
            "#b= followed by the book's code."
        )
    book = _book(md5, timeout)
    entry, btih, magnet = _loose_torrent(book)
    title = str(book.get("titulo") or "").strip() or "Untitled"
    size = book.get("tamano")
    seeders = entry.get("seeders")
    item = torrent_backend._item(
        SOURCE,
        btih,
        title,
        magnet=magnet,
        artist=str(book.get("autor") or "").strip(),
        seeders=seeders if isinstance(seeders, int) else 0,
        size_bytes=size if isinstance(size, int) else 0,
        file_md5=md5,
        url=str(url),
    )
    return [item], title

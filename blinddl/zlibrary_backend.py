# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Z-Library: search and download through the site's own mobile API (EAPI).

Z-Library itself answers every clearnet domain with an account wall and a
bot challenge, which is why it was left out of the book search at first.
GitHub's clients (heartleo/zlib, ZlibraryKO/zlibrary.koplugin) show the
supported way in: the EAPI the official Android app uses returns structured
JSON and needs no challenge solved --

    POST /eapi/user/login        email + password -> remix_userid/userkey
    POST /eapi/book/search       message, page, limit -> books
    GET  /eapi/book/{id}/{hash}/file -> the file's download link

blindDL follows heartleo/zlib's storage rule: the password is used for the
login call and never kept. Only the remix session pair the server returns
is stored (in config, the way Deezer's ARL is), and every later call sends
it as headers. Some accounts cannot password-login to the EAPI at all --
the server says "Authorization failed" for them while the same account
works in a browser -- so that error is shown as it arrives rather than
retried against another mirror.

curl_cffi does the talking, as it does for Library Genesis: several EAPI
domains refuse clients that do not present a current browser fingerprint
on their web paths, and the same transport is accepted on the EAPI.
"""

from __future__ import annotations

SOURCE_ZLIBRARY = "Z-Library"

# Domains measured working for the EAPI by heartleo/zlib (late 2026) and
# watched by open-slum.org. Tried in order; the first that answers a login
# or a search is remembered for the session.
DOMAINS = (
    "z-lib.gd",
    "z-lib.gl",
    "z-library.ec",
    "zlib.bz",
    "article.sk",
    "articles.sk",
    "z-lib.by",
    "z-library.qa",
    "z-library.website",
)
HTTP_TIMEOUT_S = 25
DOWNLOAD_TIMEOUT_S = 300
SEARCH_LIMIT = 100

_working_domain = None


class ZLibraryError(RuntimeError):
    """Z-Library refused or failed to answer."""


class ZLibraryLoginFailed(ZLibraryError):
    """The login endpoint rejected the account or the credentials."""


def _requests():
    """curl_cffi's requests, imported late so a missing install is survivable."""
    from curl_cffi import requests as curl_requests

    return curl_requests


def _headers(session=None):
    headers = {
        "Accept": "application/json",
        # Search rejects requests without a client source, credentials or
        # not; the other endpoints do not check it.
        "source": "android",
    }
    if session:
        if session.get("userid"):
            headers["remix-userid"] = str(session["userid"])
        if session.get("userkey"):
            headers["remix-userkey"] = str(session["userkey"])
    return headers


def _cookies(session=None):
    if not session:
        return {}
    cookies = {}
    if session.get("userid"):
        cookies["remix_userid"] = str(session["userid"])
    if session.get("userkey"):
        cookies["remix_userkey"] = str(session["userkey"])
    return cookies


def _eapi(method, path, session=None, data=None, timeout=HTTP_TIMEOUT_S,
          stream=False):
    """One EAPI call against the remembered (or first answering) domain."""
    global _working_domain
    domains = list(DOMAINS)
    saved = (session or {}).get("domain") or _working_domain
    if saved in domains:
        domains.remove(saved)
        domains.insert(0, saved)
    last_error = None
    for domain in domains:
        try:
            response = _requests().request(
                method, f"https://{domain}{path}", data=data,
                headers=_headers(session), cookies=_cookies(session),
                impersonate="chrome", timeout=timeout, stream=stream)
        except Exception as exc:  # noqa: BLE001 - try the next domain
            last_error = exc
            continue
        if response.status_code >= 500:
            # Up, but not working: another domain may be.
            last_error = f"{domain} answered {response.status_code}"
            continue
        _working_domain = domain
        return response, domain
    raise ZLibraryError(f"No Z-Library domain answered: {last_error}")


def _json(response, what):
    if response.status_code != 200:
        raise ZLibraryError(
            f"Z-Library answered {response.status_code} for {what}.")
    try:
        payload = response.json()
    except ValueError:
        raise ZLibraryError(
            f"Z-Library's {what} answer was not JSON. The domain may be "
            "showing a browser check; try again later.")
    if payload.get("success") != 1:
        raise ZLibraryError(str(payload.get("error") or f"{what} was refused"))
    return payload


def signed_in(session):
    """Whether a stored session pair exists to search with."""
    return bool(session and session.get("userid") and session.get("userkey"))


def login(email, password, timeout=HTTP_TIMEOUT_S):
    """Log in once and return the session pair to store. Password is not kept.

    Returns {"userid", "userkey", "domain"}; raises ZLibraryLoginFailed
    with the server's own words when the account cannot log in this way.
    """
    try:
        response, domain = _eapi(
            "POST", "/eapi/user/login",
            data={"email": email, "password": password}, timeout=timeout)
    except ZLibraryError as exc:
        raise ZLibraryLoginFailed(str(exc)) from exc
    try:
        payload = response.json()
    except ValueError:
        raise ZLibraryLoginFailed(
            f"Z-Library answered {response.status_code} for the login, "
            "and not with JSON. The domain may be showing a browser "
            "check; try again later.")
    if payload.get("success") != 1:
        raise ZLibraryLoginFailed(
            str(payload.get("error") or "login was rejected"))
    user = payload.get("user") or {}
    userid = str(user.get("id") or "")
    userkey = str(user.get("remix_userkey") or user.get("remix_user_key") or "")
    if not userid or not userkey:
        raise ZLibraryLoginFailed(
            "Z-Library's login answer carried no session to store.")
    return {"userid": userid, "userkey": userkey, "domain": domain}


def search(query, session=None, timeout=HTTP_TIMEOUT_S):
    """Search, signed in or not. Returns raw book dicts.

    The EAPI answers an anonymous search on the domains blindDL uses
    (measured live), so results are visible before any sign-in; only the
    file request below insists on the stored session.
    """
    response, _domain = _eapi(
        "POST", "/eapi/book/search", session=session,
        data={"message": query, "page": 1, "limit": SEARCH_LIMIT},
        timeout=timeout)
    payload = _json(response, "search")
    books = []
    for book in payload.get("books") or ():
        book_id = str(book.get("id") or "")
        book_hash = str(book.get("hash") or "")
        if not book_id or not book_hash or not book.get("title"):
            continue
        try:
            size = int(book.get("filesize") or 0)
        except (TypeError, ValueError):
            size = 0
        books.append({
            "book_id": book_id,
            "hash": book_hash,
            "title": str(book["title"]).strip(),
            "author": str(book.get("author") or "").strip(),
            "year": str(book.get("year") or ""),
            "format": str(book.get("extension") or "").upper(),
            "size_bytes": size,
        })
    return books


def download_url(book_id, book_hash, session, timeout=HTTP_TIMEOUT_S):
    """Resolve one book to the file URL its download link points at."""
    if not signed_in(session):
        raise ZLibraryError(
            "Z-Library needs a sign-in first: Settings, Accounts, "
            "Z-Library.")
    response, domain = _eapi(
        "GET", f"/eapi/book/{book_id}/{book_hash}/file", session=session,
        timeout=timeout)
    payload = _json(response, "file request")
    link = ((payload.get("file") or {}).get("downloadLink")
            or payload.get("downloadLink") or payload.get("url")
            or payload.get("link") or "")
    if not link:
        raise ZLibraryError("Z-Library returned no file link for that book.")
    if link.startswith("/"):
        link = f"https://{domain}{link}"
    return str(link)


def open_stream(url, session=None, timeout=DOWNLOAD_TIMEOUT_S):
    """Start a streamed GET for a resolved file URL, session attached."""
    return _requests().get(
        url, headers=_headers(session), cookies=_cookies(session),
        impersonate="chrome", timeout=timeout, allow_redirects=True,
        stream=True)

# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Adult-media providers and native BoyfriendTV URL extraction.

The EchterAlsFake libraries are deliberately imported only when a provider is
used. They require Python 3.12+ and retain their upstream licenses; blindDL
does not copy their source into this module.

Every public function is synchronous because blindDL calls backends from worker
threads.  A fresh API client and event loop is used for every operation; video
objects from a search are reduced to their public URL and fetched again by the
download worker, avoiding reuse of HTTP sessions bound to a closed loop.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import html
import importlib
import importlib.util
import inspect
import json
import logging
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, fields
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlencode, urljoin, urlparse

import requests

from . import creator_backend, search_order, ytdlp_backend
from .search_order import ORDER_POPULAR, ORDER_RECENT, ORDER_RELEVANCE


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    module: str
    domains: tuple[str, ...]
    search_method: str | None = None
    search_kwargs: dict = field(default_factory=dict)
    config_class: str = "DownloadConfigHLS"
    download_style: str = "standard"
    search_categories: tuple[str, ...] = ()


CONTENT_STRAIGHT = "straight"
CONTENT_GAY = "gay"
CONTENT_LESBIAN = "lesbian"
CONTENT_BISEXUAL = "bisexual"
CONTENT_TRANS = "trans"
CONTENT_CATEGORIES = (
    CONTENT_STRAIGHT,
    CONTENT_GAY,
    CONTENT_LESBIAN,
    CONTENT_BISEXUAL,
    CONTENT_TRANS,
)
CONTENT_QUERY_TERMS = {
    CONTENT_STRAIGHT: "straight",
    CONTENT_GAY: "gay",
    CONTENT_LESBIAN: "lesbian",
    CONTENT_BISEXUAL: "bisexual",
    CONTENT_TRANS: "trans",
}
XNXX_CONTENT_MODES = {
    CONTENT_STRAIGHT: "",
    CONTENT_GAY: "/gay",
    CONTENT_LESBIAN: "/lesbian",
    CONTENT_BISEXUAL: "/bisexual",
    CONTENT_TRANS: "/trans",
}
THISVID_CONTENT_PATHS = {
    CONTENT_STRAIGHT: "female/",
    CONTENT_GAY: "male/",
    CONTENT_LESBIAN: "female/",
    CONTENT_BISEXUAL: "search/",
    CONTENT_TRANS: "female/",
}
XHAMSTER_CONTENT_PATHS = {
    CONTENT_STRAIGHT: "search/",
    CONTENT_GAY: "gay/search/",
    CONTENT_LESBIAN: "search/",
    CONTENT_BISEXUAL: "search/",
    CONTENT_TRANS: "shemale/search/",
}

# Some sites mix explicitly trans-tagged videos into their nominal gay feeds.
# Keep this deliberately limited to unambiguous metadata terms: gender
# expression such as "femboy" or "crossdresser" is not itself trans content.
_TRANS_RESULT_PATTERN = re.compile(
    r"(?ix)\b(?:"
    r"shemales?|tranny|trannies|trans|transgender(?:ed)?|transsexuals?|"
    r"trans(?:woman|women|man|men|girl|girls|boy|boys)|"
    r"ladyboys?|t[-\s]?girls?|futanari|ftm|mtf|ts"
    r")\b"
)
# ``wom[ae]n`` rather than ``women?``: the latter never matched the singular,
# which let the most direct female label of all through.  The relationship
# prefixes catch the glued compounds these sites write as one word.
_FEMALE_RESULT_PATTERN = re.compile(
    r"(?ix)\b(?:"
    r"wom[ae]n|female|girls?|girlfriends?|brides?|"
    r"(?:step|god|grand|foster|half|ex)?[-\s]?"
    r"(?:mothers?|moms?|momm(?:y|ies)|daughters?|sisters?|aunts?|"
    r"wives|wife)|"
    r"milfs?|grann(?:y|ies)|lesbians?|femdom|cowgirls?|latinas?|"
    r"puss(?:y|ies)|vaginas?|clits?|cunts?|boobs?|tits?|breasts?|"
    r"busty|[a-z][-\s]?cups?|actresses?|schoolgirls?|cheerleaders?|"
    r"she|her|fisse"
    r")\b"
)
# Female labels that are decisive in a title or performer name but meaningless
# in a site's tag cloud, where they ride along on plenty of gay videos.  These
# are matched against the title and performer only.
_FEMALE_TITLE_PATTERN = re.compile(
    r"(?ix)\b(?:babes?|chicks?|gals?|lad(?:y|ies)|miss|mistress(?:es)?)\b"
)
_BISEXUAL_RESULT_PATTERN = re.compile(
    r"(?ix)\b(?:bisexual\w*|bi|biphoria)\b"
)
_GAY_MALE_RESULT_PATTERN = re.compile(
    r"(?ix)\b(?:"
    r"gay|males?|boys?|boyfriends?|husbands?|twinks?|bears?|"
    r"dadd(?:y|ies)|jocks?|hunks?|studs?"
    r")\b"
)
_TRUSTED_GAY_CATALOGS = {
    "mymusclevideo", "thisvid", "xhamster", "xnxx",
    "gay0day", "gayporno", "gayfuckporn", "icegay", "machotube", "homo",
    "thegay", "aebn",
}

# Gay-only catalogs blindDL parses directly.  Their own search is already the
# orientation filter, so the user's query travels unchanged, and their results
# are trusted gay catalog entries even when a title uses the "straight cop"
# kink label.
_GAY_ONLY_CATALOGS = {
    "mymusclevideo", "gay0day", "gayporno", "gayfuckporn",
    "icegay", "machotube", "homo", "thegay",
}

# TheGay's search listings are rendered client-side, but each public video
# page has a stable ID and a first-party JSON endpoint the site's own player
# uses to obtain a short-lived media URL.  It is therefore supported as a
# direct-link provider rather than pretending its HTML search is reliable.
_THEGAY_VIDEO_PATH = re.compile(r"^/videos/(\d+)/[^/]+/?$")
_THEGAY_URL_ALPHABET = (
    "АВСDЕFGHIJKLМNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.,~"
)

# Search URL template (receives the quoted query), the video-page URL
# pattern, and what is appended to the search URL for page N, for each
# directly-parsed gay catalog.
_GAY_CATALOG_SEARCH = {
    "gay0day": (
        "https://gay0day.com/search/{}/",
        r"https://gay0day\.com/videos/\d+/[^/]+/?",
        "{}/",
    ),
    "gayporno": (
        "https://www.gayporno.fm/search/{}",
        r"https://www\.gayporno\.fm/[^/]+_\d+\.html",
        "?page={}",
    ),
    "gayfuckporn": (
        "https://www.gayfuckporn.com/s.php?search={}",
        r"https://www\.gayfuckporn\.com/[^/]+/\d+\.html",
        "&page={}",
    ),
    "icegay": (
        "https://www.icegay.tv/search/{}",
        r"https://www\.icegay\.tv/movies/\d+/[^/]+",
        "?page={}",
    ),
    "machotube": (
        "https://www.machotube.tv/search/{}",
        r"https://www\.machotube\.tv/movies/\d+/[^/]+",
        "?page={}",
    ),
    "homo": (
        "https://homo.xxx/search/{}/",
        r"https://homo\.xxx/videos/\d+/",
        "{}/",
    ),
}


# Search result pages each wrapper may walk. Their pages hold 20-40 videos, so
# one page left most sites near 30 results; the iterators are lazy and the
# drain stops at MAX_RESULTS_PER_SITE, so pages past that are never fetched.
_SEARCH_PAGES = 10

# All repositories explicitly named unofficial-api-for-* on the upstream
# account as of 2026-08-02, plus ThisVid through yt-dlp and native public-page
# search. Beeg and archived Porngo are URL-only because their clients expose
# no search method; Sex.com is an image/pin provider.
PROVIDERS = {
    provider.key: provider
    for provider in (
        Provider(
            "aebn", "AEBN", "aebn_dl", ("aebn.com", "aebn.net"), "search",
            config_class="", download_style="aebn",
            search_categories=(CONTENT_STRAIGHT, CONTENT_GAY),
        ),
        Provider("beeg", "Beeg", "beeg_api", ("beeg.com",)),
        Provider(
            "eporner", "EPorner", "eporner_api", ("eporner.com",),
            "search_videos",
            {
                "sorting_gay": "1",
                "sorting_order": "most-popular",
                "sorting_low_quality": "1",
                "per_page": 200,
                "pages": 1,
                "load_html": False,
                "load_api": False,
            },
            "DownloadConfigRAW", "eporner",
        ),
        Provider(
            "gay0day", "Gay0Day", "yt_dlp", ("gay0day.com",), "search",
            download_style="ytdlp", search_categories=(CONTENT_GAY,),
        ),
        Provider(
            "gayfuckporn", "GayFuckPorn", "yt_dlp",
            ("gayfuckporn.com",), "search",
            download_style="ytdlp", search_categories=(CONTENT_GAY,),
        ),
        Provider(
            "gayporno", "GayPorno.fm", "yt_dlp", ("gayporno.fm",),
            "search", download_style="ytdlp",
            search_categories=(CONTENT_GAY,),
        ),
        Provider(
            "homo", "HomoXXX", "yt_dlp", ("homo.xxx",), "search",
            download_style="ytdlp", search_categories=(CONTENT_GAY,),
        ),
        Provider(
            "hqporner", "HQPorner", "hqporner_api", ("hqporner.com",),
            "search_videos", {"pages": _SEARCH_PAGES, "load_html": False},
            "DownloadConfigRAW", search_categories=(CONTENT_STRAIGHT,),
        ),
        Provider(
            "icegay", "IceGay", "yt_dlp", ("icegay.tv",), "search",
            download_style="ytdlp", search_categories=(CONTENT_GAY,),
        ),
        Provider(
            "machotube", "MachoTube", "yt_dlp", ("machotube.tv",),
            "search", download_style="ytdlp",
            search_categories=(CONTENT_GAY,),
        ),
        Provider(
            "justforfans", "JustForFans", "requests", ("justfor.fans",),
            config_class="", download_style="creator",
        ),
        Provider(
            "missav", "MissAV", "missav_api", ("missav.ws",),
            "search", {"video_count": 200, "load_html": True},
            search_categories=(CONTENT_STRAIGHT,),
        ),
        Provider(
            "mymusclevideo", "MyMuscleVideo", "yt_dlp",
            ("mymusclevideo.com",), "search", download_style="ytdlp",
            search_categories=("gay",),
        ),
        Provider(
            "onlyfans", "OnlyFans", "requests", ("onlyfans.com",),
            config_class="", download_style="creator",
        ),
        Provider(
            "porngo", "Porngo (archived)", "porngo_api", ("porngo.com",),
            config_class="", download_style="porngo",
        ),
        Provider(
            "pornhub", "Pornhub", "pornhub_api", ("pornhub.com",),
            "search_videos", {"pages": _SEARCH_PAGES, "load_html": False,
                              "load_api": True},
        ),
        Provider(
            "porntrex", "Porntrex", "porntrex_api", ("porntrex.com",),
            "search", {"pages": _SEARCH_PAGES, "load_html": False},
            "DownloadConfigRAW",
        ),
        Provider(
            "redtube", "RedTube", "redtube_api", ("redtube.com",),
            "search", {"pages": _SEARCH_PAGES, "load_html": False},
        ),
        Provider(
            "sex", "Sex.com (archived)", "sex_api", ("sex.com",),
            config_class="", download_style="pin",
        ),
        Provider(
            "spankbang", "SpankBang", "spankbang_api", ("spankbang.com",),
            config_class="DownloadConfigHLS", download_style="spankbang",
        ),
        Provider(
            "thumbzilla", "Thumbzilla", "thumbzilla_api",
            ("thumbzilla.com",),
        ),
        Provider(
            "thisvid", "ThisVid", "yt_dlp", ("thisvid.com",),
            "search", download_style="ytdlp",
        ),
        Provider(
            "thegay", "TheGay", "requests", ("thegay.com",),
            "search", download_style="thegay",
            search_categories=(CONTENT_GAY,),
        ),
        Provider(
            "tube8", "Tube8", "tube8_api", ("tube8.com",),
            "search", {"pages": _SEARCH_PAGES, "load_html": False},
        ),
        Provider(
            "xfreehd", "XFreeHD", "xfreehd_api", ("xfreehd.com",),
            "search", {"pages": _SEARCH_PAGES, "load_html": False},
            "DownloadConfigRAW",
        ),
        Provider(
            "xhamster", "xHamster", "xhamster_api", ("xhamster.com",),
            "search_videos", {"pages": _SEARCH_PAGES, "load_html": False,
                              "minimum_quality": "720p"},
        ),
        Provider(
            "xnxx", "XNXX", "xnxx_api", ("xnxx.com",),
            "search_videos", {"pages": _SEARCH_PAGES, "load_html": False},
        ),
        Provider(
            "xvideos", "XVideos", "xvideos_api",
            ("xvideos.com", "xvideos2.com"),
            "search", {"pages": _SEARCH_PAGES, "load_html": False},
        ),
        Provider(
            "youporn", "YouPorn", "youporn_api", ("youporn.com",),
            "search_videos", {"pages": _SEARCH_PAGES, "fetch_html": True},
        ),
    )
}

# The sort each provider's own search takes, by blindDL order. These were
# read off the installed wrapper signatures rather than guessed: most of the
# EchterAlsFake APIs expose only their site's relevance ranking, and the ones
# that do sort each spell it differently.
#
# XNXX is the odd one. Its wrapper puts both the content category and its
# hits ranking in the same `mode` path segment, and blindDL already spends
# that on keeping gay results out of a straight search, so popularity has
# nowhere to go. Its `upload_time` filter is separate, so "most recent"
# narrows the search to the last month instead -- a real move towards recent
# uploads, which is why XNXX is listed for that order and not the other.
PROVIDER_SORTS = {
    "eporner": {
        ORDER_RECENT: {"sorting_order": "latest"},
        ORDER_POPULAR: {"sorting_order": "most-popular"},
    },
    "pornhub": {
        ORDER_RECENT: {"sort_by": "mr"},     # most recent
        ORDER_POPULAR: {"sort_by": "mv"},    # most viewed
    },
    "xhamster": {
        ORDER_RECENT: {"sort_by": "newest"},
        ORDER_POPULAR: {"sort_by": "views"},
    },
    "xnxx": {
        ORDER_RECENT: {"upload_time": "/month"},
    },
    "xvideos": {
        ORDER_RECENT: {"sorting_sort": "uploaddate"},
        ORDER_POPULAR: {"sorting_sort": "views"},
    },
    "youporn": {
        ORDER_RECENT: {"filter_relevance": "date"},
        ORDER_POPULAR: {"filter_relevance": "views"},
    },
}
ORDER_SUPPORT = {key: frozenset(sorts) for key, sorts in PROVIDER_SORTS.items()}


def supports_order(key, order):
    """Whether one provider's own search can answer *order*."""
    return search_order.supported(ORDER_SUPPORT, key, order)


BOYFRIEND_KEY = "boyfriendtv"
BOYFRIEND_LABEL = "BoyfriendTV"
BOYFRIEND_DOMAINS = ("boyfriendtv.com",)
MAX_RESULTS_PER_SITE = 200
_aebn_init_lock = threading.Lock()
_provider_logging_lock = threading.Lock()
_provider_logging_depth = 0
_provider_previous_logging_level = logging.NOTSET

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0 Safari/537.36"
)

# These tube sites sign every CDN URL with an expiry, and a cached page can
# serve a key that has already run out: previewing or downloading then fails
# with HTTP 403. The site's own player POSTs the page's <source> URLs to its
# /ah/sign endpoint and receives freshly signed URLs, so blindDL does the
# same before previewing or downloading anything from them.
_TUBE_SIGN_KEYS = frozenset(("gayporno", "icegay", "machotube", "gayfuckporn"))
_TUBE_END_RE = re.compile(r"end(?:%3D|=)(\d+)")
_tube_sign_endpoints = {}


def _tube_sign_endpoint(page_url):
    """The /ah/sign token endpoint the site's own player uses, if any."""
    if not page_url:
        return None
    host = urlparse(page_url).netloc
    if host in _tube_sign_endpoints:
        return _tube_sign_endpoints[host]
    endpoint = None
    try:
        response = requests.get(
            page_url, headers={"User-Agent": _UA}, timeout=30)
        response.raise_for_status()
        match = re.search(r'data-v-update-url="([^"]+)"', response.text)
        if match:
            update = urlparse(match.group(1))
            endpoint = f"{update.scheme}://{update.netloc}/ah/sign"
    except requests.RequestException:
        endpoint = None
    if endpoint is not None:
        _tube_sign_endpoints[host] = endpoint
    return endpoint


def _tube_sign_info(info):
    """Re-sign expired CDN keys through the tube network's /ah/sign endpoint.

    Formats whose ``end`` timestamp is still comfortably ahead are left
    alone; a stale or soon-expiring key is re-signed in place so previews
    and downloads see a URL the CDN will actually serve.
    """
    formats = info.get("formats") or []
    now = time.time()
    stale = False
    for fmt in formats:
        match = _TUBE_END_RE.search(fmt.get("url") or "")
        if not match:
            continue
        try:
            end = int(match.group(1))
        except ValueError:
            continue
        if end - now <= 3600:
            stale = True
            break
    if not stale:
        return
    sign = _tube_sign_endpoint(
        info.get("webpage_url") or info.get("original_url") or "")
    if not sign:
        return
    urls = {"mp4": {}}
    for fmt in formats:
        url = fmt.get("url") or ""
        if not url:
            continue
        if "m3u8" in url.lower() or "mpegurl" in (fmt.get("protocol") or ""):
            urls["hls"] = url
        else:
            urls["mp4"][
                str(fmt.get("height") or fmt.get("format_id") or "720")
            ] = url
    try:
        response = requests.post(
            sign, json={"urls": urls},
            headers={
                "User-Agent": _UA,
                "Content-Type": "application/json;charset=UTF-8",
            },
            timeout=30,
        )
        response.raise_for_status()
        fresh = (response.json() or {}).get("urls") or {}
    except (requests.RequestException, ValueError):
        return
    fresh_mp4 = fresh.get("mp4")
    if isinstance(fresh_mp4, str):
        fresh_mp4 = {"720": fresh_mp4}
    if isinstance(fresh_mp4, dict) and fresh_mp4:
        for fmt in formats:
            url = fmt.get("url") or ""
            if "m3u8" in url.lower():
                continue
            key = str(fmt.get("height") or fmt.get("format_id") or "720")
            if key in fresh_mp4:
                fmt["url"] = fresh_mp4[key]
        if info.get("url"):
            info["url"] = next(iter(fresh_mp4.values()))
    fresh_hls = fresh.get("hls")
    if fresh_hls:
        for fmt in formats:
            if "m3u8" in (fmt.get("url") or "").lower():
                fmt["url"] = fresh_hls


# HomoXXX serves its streams as an HLS master playlist behind a get_file URL
# that ends in .mp4/, which yt-dlp's generic extractor mistakes for a direct
# file and would save as playlist text. Resolving the master to its best
# variant gives previews and downloads a real .m3u8 stream.
_HLS_WRAPPER_KEYS = frozenset(("homo",))


def _best_hls_variant(master, base_url=""):
    """The highest-bandwidth variant URL in an HLS master playlist."""
    best_url = None
    best_bw = -1
    pending_bw = None
    for line in master.splitlines():
        match = re.search(r"BANDWIDTH=(\d+)", line)
        if match:
            pending_bw = int(match.group(1))
            continue
        line = line.strip()
        if line and not line.startswith("#"):
            resolved = urljoin(base_url, line) if base_url else line
            if (resolved.startswith("http") and pending_bw is not None
                    and pending_bw > best_bw):
                best_bw, best_url = pending_bw, resolved
            pending_bw = None
    return best_url


def _hls_wrapper_fix(info):
    """Resolve a get_file URL that serves an HLS master playlist.

    Returns the best variant URL (or None when there is nothing to resolve);
    the extracted formats are rewritten to point at it either way.
    """
    url = info.get("url") or ""
    if "get_file" not in url:
        return None
    try:
        response = requests.get(
            url, headers={"User-Agent": _UA,
                          "Referer": info.get("webpage_url") or url},
            timeout=30,
        )
        response.raise_for_status()
        text = response.text
    except requests.RequestException:
        return None
    if "#EXTM3U" not in text:
        return None
    best = _best_hls_variant(text, url)
    if not best:
        return None
    info["url"] = best
    for fmt in info.get("formats") or []:
        fmt["url"] = best
    return best


def stream_fix_for(provider_key):
    """Return the fix callback a provider's streams need, or None."""
    if provider_key in _TUBE_SIGN_KEYS:
        return _tube_sign_info
    if provider_key in _HLS_WRAPPER_KEYS:
        return _hls_wrapper_fix
    return None


@contextmanager
def _silence_provider_logging():
    """Keep third-party provider diagnostics out of the accessible UI console."""
    global _provider_logging_depth, _provider_previous_logging_level
    with _provider_logging_lock:
        if _provider_logging_depth == 0:
            _provider_previous_logging_level = logging.root.manager.disable
            logging.disable(logging.CRITICAL)
        _provider_logging_depth += 1
    try:
        yield
    finally:
        with _provider_logging_lock:
            _provider_logging_depth -= 1
            if _provider_logging_depth == 0:
                logging.disable(_provider_previous_logging_level)


class _ThisVidSearchParser(HTMLParser):
    """Extract public ThisVid result links without external parser packages."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self.seen = set()
        # Python 3.14.7 added HTMLParser._pending for its input buffer. Keep
        # card state under a distinct name instead of clobbering that buffer.
        self._pending_item = None
        self._pending_private = False

    @staticmethod
    def _marks_private(values):
        classes = set((values.get("class") or "").casefold().split())
        return (
            "private" in classes
            or (values.get("alt") or "").strip().casefold() == "private"
        )

    def _finish_pending(self):
        if self._pending_item is None:
            return
        url, title = self._pending_item
        if not self._pending_private and url not in self.seen:
            self.seen.add(url)
            self.items.append((url, title))
        self._pending_item = None
        self._pending_private = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if self._pending_item is not None:
            self._pending_private = (
                self._pending_private or self._marks_private(values))
        if tag.casefold() != "a":
            return
        classes = set((values.get("class") or "").split())
        if "tumbpu" not in classes:
            return
        # A malformed result without a closing anchor must not absorb the
        # privacy state of the next card.
        self._finish_pending()
        url = urljoin("https://thisvid.com/", values.get("href") or "")
        parsed = urlparse(url)
        if (not _host_matches(parsed.hostname, ("thisvid.com",))
                or "/videos/" not in parsed.path):
            return
        slug = parsed.path.rstrip("/").rsplit("/", 1)[-1]
        title = html.unescape(values.get("title") or "").strip()
        if not title:
            title = slug.replace("-", " ").strip().title()
        self._pending_item = (url, title)
        self._pending_private = self._marks_private(values)

    def handle_endtag(self, tag):
        if tag.casefold() == "a":
            self._finish_pending()

    def close(self):
        super().close()
        self._finish_pending()


class _ThisVidPlaylistParser(HTMLParser):
    """Extract public and private cards from a ThisVid playlist view."""

    def __init__(self, playlist_id):
        super().__init__(convert_charrefs=True)
        self.playlist_id = str(playlist_id)
        self.items = []
        self.seen = set()
        self.heading = ""
        self._in_h1 = False
        self._heading_parts = []
        self._pending_item = None
        self._pending_private = False

    def _finish_pending(self):
        if self._pending_item is not None:
            direct_url, title = self._pending_item
            if direct_url not in self.seen:
                self.seen.add(direct_url)
                self.items.append(
                    (direct_url, title, self._pending_private))
        self._pending_item = None
        self._pending_private = False

    def handle_starttag(self, tag, attrs):
        folded = tag.casefold()
        values = dict(attrs)
        if folded == "h1":
            self._in_h1 = True
            return
        if self._pending_item is not None:
            classes = set((values.get("class") or "").casefold().split())
            if "private" in classes or values.get("alt", "").casefold() == "private":
                self._pending_private = True
        if folded != "a":
            return
        classes = set((values.get("class") or "").casefold().split())
        if "tumbpu" not in classes:
            return
        parsed = urlparse(values.get("href") or "")
        match = re.fullmatch(r"/playlist/(\d+)/video/([^/]+)/", parsed.path)
        if not match or match.group(1) != self.playlist_id:
            return
        title = html.unescape(values.get("title") or "").strip()
        if not title:
            return
        direct_url = f"https://thisvid.com/videos/{match.group(2)}/"
        self._pending_item = (direct_url, title)

    def handle_data(self, data):
        if self._in_h1:
            self._heading_parts.append(data)

    def handle_endtag(self, tag):
        folded = tag.casefold()
        if folded == "a":
            self._finish_pending()
        elif folded == "h1":
            self._in_h1 = False
            self.heading = html.unescape(
                " ".join(self._heading_parts)).strip()

    def close(self):
        super().close()
        self._finish_pending()


class _MyMuscleVideoSearchParser(HTMLParser):
    """Extract titled public video cards from MyMuscleVideo search pages."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self.seen = set()

    def handle_starttag(self, tag, attrs):
        if tag.casefold() != "a":
            return
        values = dict(attrs)
        url = urljoin("https://mymusclevideo.com/", values.get("href") or "")
        parsed = urlparse(url)
        if (not _host_matches(parsed.hostname, ("mymusclevideo.com",))
                or not re.fullmatch(r"/\d+/[^/]+/", parsed.path)
                or url in self.seen):
            return
        title = html.unescape(values.get("title") or "").strip()
        if not title:
            return
        self.seen.add(url)
        self.items.append((url, title))


class _XHamsterSearchParser(HTMLParser):
    """Extract current xHamster video cards when its API parser is stale."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self.seen = set()

    def handle_starttag(self, tag, attrs):
        if tag.casefold() != "a":
            return
        values = dict(attrs)
        if values.get("data-role") != "thumb-link":
            return
        url = values.get("href") or ""
        parsed = urlparse(url)
        if (not _host_matches(parsed.hostname, ("xhamster.com",))
                or not parsed.path.startswith("/videos/") or url in self.seen):
            return
        title = html.unescape(
            values.get("aria-label") or values.get("title") or "").strip()
        if not title:
            return
        self.seen.add(url)
        self.items.append((url, title))


class _GaySearchParser(HTMLParser):
    """Extract titled video cards from the gay tube sites blindDL parses.

    Cards put the title in the anchor's ``title`` attribute on most sites;
    GayFuckPorn leaves the anchor bare and titles the ``<img alt=...>`` inside
    it instead, so the first ``alt`` text seen under a pending card is adopted
    when the anchor itself is unnamed.
    """

    def __init__(self, url_pattern, base_url):
        super().__init__(convert_charrefs=True)
        self.url_pattern = re.compile(url_pattern)
        self.base_url = base_url
        self.items = []
        self.seen = set()
        # Python 3.14.7 added HTMLParser._pending for its input buffer. Keep
        # card state under a distinct name instead of clobbering that buffer.
        self._pending_item = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if self._pending_item is not None and not self._pending_item[1]:
            alt = html.unescape((values.get("alt") or "").strip())
            if alt:
                self._pending_item = (self._pending_item[0], alt)
        if tag.casefold() != "a":
            return
        url = urljoin(self.base_url, values.get("href") or "")
        if not self.url_pattern.search(url):
            return
        title = html.unescape((values.get("title") or "").strip())
        self._pending_item = (url, title)

    def handle_endtag(self, tag):
        if tag.casefold() != "a" or self._pending_item is None:
            return
        url, title = self._pending_item
        self._pending_item = None
        if title and url not in self.seen:
            self.seen.add(url)
            self.items.append((url, title))

    def close(self):
        super().close()
        if self._pending_item is not None:
            url, title = self._pending_item
            self._pending_item = None
            if title and url not in self.seen:
                self.seen.add(url)
                self.items.append((url, title))


def _later_pages(fetch, last, page_size):
    """Fetch pages 2.. side by side, enough for MAX_RESULTS_PER_SITE.

    *last* is the site's own last page number. A page that fails comes back
    empty, costing its own rows rather than the whole search.
    """
    wanted = min(last, -(-MAX_RESULTS_PER_SITE // page_size))
    if wanted < 2:
        return []

    def safe(number):
        try:
            return fetch(number)
        except Exception:  # noqa: BLE001 - one page cannot sink the search
            return ""

    with concurrent.futures.ThreadPoolExecutor(wanted - 1) as pool:
        return list(pool.map(safe, range(2, wanted + 1)))


_XHAMSTER_PAGE_SIZE = 46


def _xhamster_page_items(text):
    """``(videos, last page)`` from one xHamster search page.

    Only the first few cards are in the HTML; the rest of the page comes
    from the ``window.initials`` JSON the site renders from.
    """
    match = re.search(r"window\.initials\s*=\s*", text)
    if match is not None:
        try:
            data = json.JSONDecoder().raw_decode(text, match.end())[0]
        except ValueError:
            data = None
        if isinstance(data, dict):
            result = data.get("searchResult") or {}
            videos = [
                (thumb["pageURL"], html.unescape(str(thumb["title"])).strip())
                for thumb in result.get("videoThumbProps") or ()
                if thumb.get("pageURL") and thumb.get("title")
            ]
            pagination = data.get("pagination") or {}
            return videos, int(pagination.get("maxPages") or 1)
    parser = _XHamsterSearchParser()
    parser.feed(text)
    parser.close()
    return parser.items, 1


def _search_xhamster_fallback(query, category, order=ORDER_RELEVANCE):
    from curl_cffi.requests import Session

    categorized_query, kwargs = _search_parameters(
        PROVIDERS["xhamster"], query, category, order)
    params = {"quality": kwargs.get("minimum_quality", "720p")}
    if kwargs.get("category"):
        params["cats"] = kwargs["category"]
    # The same ?sort= the installed xhamster_api would have sent; this
    # scraper stands in for it, so it has to carry its parameters too.
    if kwargs.get("sort_by"):
        params["sort"] = kwargs["sort_by"]
    url = (
        "https://xhamster.com/" + XHAMSTER_CONTENT_PATHS[category]
        + quote(categorized_query, safe="")
    )

    def page(number):
        # One session per call: pages are fetched on separate threads.
        session = Session(impersonate="chrome")
        try:
            response = session.get(
                url, params=dict(params, page=number) if number > 1 else params,
                headers={"User-Agent": _UA}, timeout=30)
            response.raise_for_status()
            return response.text
        finally:
            session.close()

    videos, last = _xhamster_page_items(page(1))
    for text in _later_pages(page, last, _XHAMSTER_PAGE_SIZE):
        videos += _xhamster_page_items(text)[0]
    seen = set()
    videos = [video for video in videos
              if video[0] not in seen and not seen.add(video[0])]
    return [
        {
            "id": f"adult:xhamster:{video_url}",
            "kind": "adult",
            "provider": "xhamster",
            "title": title,
            "artist": "",
            "source": "xHamster",
            "duration_s": None,
            "file_size": "",
            "url": video_url,
            "adult_category": category,
        }
        for video_url, title in videos[:MAX_RESULTS_PER_SITE]
    ]


def _search_mymusclevideo(query, category):
    categorized_query, _kwargs = _search_parameters(
        PROVIDERS["mymusclevideo"], query, category)
    response = requests.get(
        "https://mymusclevideo.com/search/video/",
        params={"s": categorized_query},
        headers={"User-Agent": _UA},
        timeout=30,
    )
    response.raise_for_status()
    parser = _MyMuscleVideoSearchParser()
    parser.feed(response.text)
    parser.close()
    return [
        {
            "id": f"adult:mymusclevideo:{url}",
            "kind": "adult",
            "provider": "mymusclevideo",
            "title": title,
            "artist": "",
            "source": "MyMuscleVideo",
            "duration_s": None,
            "file_size": "",
            "url": url,
            "adult_category": category,
        }
        for url, title in parser.items[:MAX_RESULTS_PER_SITE]
    ]


def _search_gay_catalog(key, query, category):
    """Search a directly-parsed gay-only catalog for titled video cards."""
    categorized_query, _kwargs = _search_parameters(
        PROVIDERS[key], query, category)
    search_url, url_pattern, page_suffix = _GAY_CATALOG_SEARCH[key]
    parsed = urlparse(search_url.format(""))
    base_url = f"{parsed.scheme}://{parsed.netloc}/"
    if key == "homo":
        # HomoXXX answers 403 to an encoded space; its own links use hyphens.
        categorized_query = categorized_query.replace(" ", "-")
    first_url = search_url.format(quote(categorized_query, safe=""))

    def page(number):
        response = requests.get(
            first_url + (page_suffix.format(number) if number > 1 else ""),
            headers={"User-Agent": _UA},
            timeout=30,
        )
        response.raise_for_status()
        return response.text

    first = page(1)
    parser = _GaySearchParser(url_pattern, base_url)
    parser.feed(first)
    on_first = len(parser.items)
    # The pager's highest link where the site has one; sites that load more
    # by script have none, and get a second page when the first was full.
    pager = re.escape(urlparse(first_url).path.rstrip("/")) + r"[/?&][^\"']*?(\d+)/?[\"']"
    numbers = [int(n) for n in re.findall(pager, first)]
    last = max(numbers, default=2 if on_first >= 50 else 1)
    for text in _later_pages(page, last, max(on_first, 1)):
        parser.feed(text)
    parser.close()
    return [
        {
            "id": f"adult:{key}:{video_url}",
            "kind": "adult",
            "provider": key,
            "title": title,
            "artist": "",
            "source": PROVIDERS[key].label,
            "duration_s": None,
            "file_size": "",
            "url": video_url,
            "adult_category": category,
        }
        for video_url, title in parser.items[:MAX_RESULTS_PER_SITE]
    ]


def _search_thegay(query, category):
    """Search TheGay's public JSON catalog, excluding private entries."""
    response = requests.get(
        "https://thegay.com/api/videos.php",
        params={
            "params": (
                f"259200/str/relevance/{MAX_RESULTS_PER_SITE}/"
                "search..1.all.."
            ),
            "s": query,
        },
        headers={"User-Agent": _UA},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    videos = payload.get("videos", ()) if isinstance(payload, dict) else ()
    items = []
    for video in videos:
        if not isinstance(video, dict) or str(video.get("is_private")) == "1":
            continue
        video_id = str(video.get("video_id") or "").strip()
        directory = str(video.get("dir") or "").strip("/")
        title = html.unescape(str(video.get("title") or "")).strip()
        if not (video_id.isdigit() and directory and title):
            continue
        tags = html.unescape(str(video.get("tags") or "")).strip()
        categories = html.unescape(str(video.get("categories") or "")).strip()
        items.append({
            "id": f"adult:thegay:{video_id}",
            "kind": "adult",
            "provider": "thegay",
            "title": title,
            "artist": html.unescape(
                str(video.get("display_name") or video.get("username") or "")
            ).strip(),
            "source": "TheGay",
            "duration_s": _duration_seconds(video.get("duration")),
            "file_size": "",
            "url": f"https://thegay.com/videos/{video_id}/{directory}/",
            "tags": ", ".join(part for part in (tags, categories) if part),
            "adult_category": category,
        })
        if len(items) >= MAX_RESULTS_PER_SITE:
            break
    return items


def _is_mymusclevideo_playlist_url(url):
    parsed = urlparse(url)
    return (
        _host_matches(parsed.hostname, ("mymusclevideo.com",))
        and re.fullmatch(r"/playlist/\d+/[^/]+/?", parsed.path) is not None
    )


def _inspect_mymusclevideo_playlist(url, cookies_from_browser="",
                                     cookies_file=""):
    response = requests.get(url, headers={"User-Agent": _UA}, timeout=30)
    response.raise_for_status()
    parser = _MyMuscleVideoSearchParser()
    parser.feed(response.text)
    parser.close()
    if not parser.items:
        raise RuntimeError(
            "MyMuscleVideo returned no public videos for this playlist.")

    title_match = re.search(
        r"<title[^>]*>(.*?)</title>", response.text,
        re.IGNORECASE | re.DOTALL,
    )
    playlist_title = html.unescape(
        title_match.group(1) if title_match else "MyMuscleVideo playlist"
    ).strip()
    playlist_title = re.sub(
        r"\s+Playlist\s+-\s+MyMusclevideo\.com\s*$", "",
        playlist_title, flags=re.IGNORECASE,
    ).strip() or "MyMuscleVideo playlist"

    items = [
        {
            "id": f"adult:mymusclevideo:{video_url}",
            "kind": "adult",
            "provider": "mymusclevideo",
            "title": title,
            "artist": "",
            "source": "MyMuscleVideo",
            "duration_s": None,
            "file_size": "",
            "url": video_url,
            "adult_category": CONTENT_GAY,
            "cookies_from_browser": cookies_from_browser,
            "cookies_file": cookies_file,
        }
        for video_url, title in parser.items
    ]
    return items, playlist_title


def _search_thisvid(query, category):
    categorized_query, _kwargs = _search_parameters(
        PROVIDERS["thisvid"], query, category)
    path = THISVID_CONTENT_PATHS[category]

    def page(number):
        response = requests.get(
            urljoin("https://thisvid.com/",
                    path + (f"{number}/" if number > 1 else "")),
            params={"q": categorized_query},
            headers={"User-Agent": _UA},
            timeout=30,
        )
        response.raise_for_status()
        return response.text

    first = page(1)
    parser = _ThisVidSearchParser()
    parser.feed(first)
    # ThisVid lists 24 a page and links its last page, /male/8900/?q=...
    last = max((int(n) for n in re.findall(
        rf"/{re.escape(path)}(\d+)/\?q=", first)), default=1)
    # Private videos are skipped, so later pages can hold fewer than the
    # first; asking for a third more pages makes up the difference.
    for text in _later_pages(page, last, max(len(parser.items) * 3 // 4, 1)):
        parser.feed(text)
    parser.close()
    return [
        {
            "id": f"adult:thisvid:{url}",
            "kind": "adult",
            "provider": "thisvid",
            "title": title,
            "artist": "",
            "source": "ThisVid",
            "duration_s": None,
            "file_size": "",
            "url": url,
            "adult_category": category,
        }
        for url, title in parser.items[:MAX_RESULTS_PER_SITE]
    ]


def _thisvid_playlist_parts(url):
    parsed = urlparse(url)
    if not _host_matches(parsed.hostname, ("thisvid.com",)):
        return None
    match = re.fullmatch(
        r"/playlist/(\d+)/video/([^/]+)/?", parsed.path)
    return match.groups() if match else None


def _inspect_thisvid_playlist(url, cookies_from_browser="",
                               cookies_file=""):
    playlist_id, current_slug = _thisvid_playlist_parts(url)
    response = requests.get(url, headers={"User-Agent": _UA}, timeout=30)
    response.raise_for_status()
    parser = _ThisVidPlaylistParser(playlist_id)
    parser.feed(response.text)
    parser.close()

    heading_parts = parser.heading.split(":", 1)
    playlist_title = heading_parts[0].strip() or "ThisVid playlist"
    current_title = (
        heading_parts[1].strip() if len(heading_parts) == 2
        else current_slug.replace("-", " ").title()
    )
    entries = [(
        f"https://thisvid.com/videos/{current_slug}/", current_title, False,
    )]
    entries.extend(parser.items)

    items = []
    seen = set()
    for video_url, title, private in entries:
        if video_url in seen or (
                private and not (cookies_from_browser or cookies_file)):
            continue
        seen.add(video_url)
        items.append({
            "id": f"adult:thisvid:{video_url}",
            "kind": "adult",
            "provider": "thisvid",
            "title": title,
            "artist": "",
            "source": "ThisVid",
            "duration_s": None,
            "file_size": "",
            "url": video_url,
            "adult_category": CONTENT_GAY,
            "cookies_from_browser": cookies_from_browser,
            "cookies_file": cookies_file,
            "requires_login": private,
        })
    if not items:
        raise RuntimeError("ThisVid returned no accessible playlist videos.")
    return items, playlist_title


def sources_by_label():
    """Return searchable provider keys in accessible display order."""
    return sorted(
        (key for key, provider in PROVIDERS.items() if provider.search_method),
        key=lambda key: PROVIDERS[key].label.lower(),
    )


def source_label(key):
    return PROVIDERS[key].label


def unavailable_sources():
    """Search providers whose bundled Python package is not installed."""
    return {
        key for key in sources_by_label()
        if importlib.util.find_spec(PROVIDERS[key].module) is None
    }


def enabled_sources(disabled):
    disabled = set(disabled or ())
    return [key for key in sources_by_label() if key not in disabled]


def _host_matches(host, domains):
    host = (host or "").lower().rstrip(".")
    return any(host == domain or host.endswith("." + domain)
               for domain in domains)


def provider_for_url(url):
    host = urlparse(url).hostname
    for provider in PROVIDERS.values():
        if _host_matches(host, provider.domains):
            return provider
    return None


def is_boyfriendtv_url(url):
    return _host_matches(urlparse(url).hostname, BOYFRIEND_DOMAINS)


def is_supported_url(url):
    return is_boyfriendtv_url(url) or provider_for_url(url) is not None


def _import_aebn():
    if importlib.util.find_spec("aebn_dl") is None:
        raise RuntimeError(
            "AEBN support is not installed. Reinstall blindDL to restore "
            "its bundled AEBN downloader."
        )
    try:
        from aebn_dl import Downloader
        from aebn_dl import utils as aebn_utils
        from aebn_dl.custom_session import CustomSession
        from aebn_dl.movie_scraper import Movie
    except ImportError as exc:
        raise RuntimeError(f"AEBN provider could not load: {exc}") from exc
    return Downloader, Movie, CustomSession, aebn_utils


_AEBN_MOVIE_PATH = re.compile(r"^/(straight|gay)/movies/(\d+)(/[^/]*)?/?$")
_AEBN_MOBILE_PATH = re.compile(r"^/movie/(\d+)/?$")
_AEBN_PAGE_SIZE = 36
_AEBN_SEARCH_CARD = re.compile(
    r'<a href="(/(straight|gay)/movies/(\d+)/[^"#]*)">\s*<picture>\s*'
    r'<img[^>]*?\btitle="([^"]*)"'
)


def _aebn_movie_url(url):
    """Return ``(aebn.com movie URL, category)`` for any AEBN movie link.

    aebndl only understands ``https://<straight|gay>.aebn.com/<category>/
    movies/<id>/...``. Every aebn.net host redirects to the same path on
    aebn.com, and the m.aebn.net theater uses ``/movie/<id>``, which the
    straight site redirects to the right movie whatever its category.
    """
    parsed = urlparse(url)
    if not _host_matches(parsed.hostname, ("aebn.com", "aebn.net")):
        raise ValueError("AEBN URL must use aebn.com or aebn.net.")
    match = _AEBN_MOVIE_PATH.fullmatch(parsed.path)
    if match is not None:
        category, movie_id, slug = match.group(1), match.group(2), match.group(3) or ""
        return (
            f"https://{category}.aebn.com/{category}/movies/{movie_id}{slug}",
            category,
        )
    match = _AEBN_MOBILE_PATH.fullmatch(parsed.path)
    if match is not None:
        return (
            f"https://straight.aebn.com/straight/movies/{match.group(1)}",
            CONTENT_STRAIGHT,
        )
    raise ValueError(
        "AEBN support requires a movie URL from aebn.com or aebn.net."
    )


def _aebn_content_category(url):
    return _aebn_movie_url(url)[1]


def _search_aebn(query, category):
    """Search AEBN's straight or gay storefront for whole movies.

    The general search page shows only a dozen movies beside scenes and
    clips; the movies-only listing shows 36 a page, so enough pages are
    fetched side by side to reach the per-site cap. AEBN ignores its sort
    options when a query is given, so this is best match only.
    """
    if category not in (CONTENT_STRAIGHT, CONTENT_GAY):
        return []
    base = f"https://{category}.aebn.com/{category}/search/movies/page/"

    def page(number):
        response = requests.get(
            f"{base}{number}",
            params={"sysQuery": query},
            headers={"User-Agent": _UA},
            cookies={"ageGated": "true"},
            timeout=30,
        )
        response.raise_for_status()
        return response.text

    first = page(1)
    # The pager links the last page; asking past it returns unrelated
    # filler movies rather than an empty page.
    last = max((int(n) for n in re.findall(
        rf"/{category}/search/movies/page/(\d+)", first)), default=1)
    pages = [first, *_later_pages(page, last, _AEBN_PAGE_SIZE)]
    items = []
    seen = set()
    for path, _cat, movie_id, title in _AEBN_SEARCH_CARD.findall(
            "".join(pages)):
        if movie_id in seen:
            continue
        seen.add(movie_id)
        items.append({
            "id": f"adult:aebn:{movie_id}",
            "kind": "adult",
            "provider": "aebn",
            "title": html.unescape(title).strip(),
            "artist": "",
            "source": "AEBN",
            "duration_s": None,
            "file_size": "",
            "url": f"https://{category}.aebn.com{path}",
            "adult_category": category,
        })
        if len(items) >= MAX_RESULTS_PER_SITE:
            break
    return items


def _aebn_full_manifest(manifest, base_url, duration_s):
    """Turn AEBN's 30-second preview MPD into one for the whole movie.

    The preview manifest names the movie's real segment files but starts
    numbering mid-movie and lasts half a minute. Every segment from 0 to the
    end is served from the same path, which is how aebndl downloads the full
    movie; numbering from 0 for the movie's whole length lets a player do
    the same.
    """
    text = manifest.decode("utf-8") if isinstance(manifest, bytes) else manifest
    text = re.sub(r'mediaPresentationDuration="[^"]*"',
                  f'mediaPresentationDuration="PT{int(duration_s)}S"', text)
    text = re.sub(r'startNumber="\d+"', 'startNumber="0"', text)
    text = re.sub(r'presentationTimeOffset="\d+"',
                  'presentationTimeOffset="0"', text)
    base = html.escape(base_url.rstrip("/") + "/", quote=False)
    text, count = re.subn(r"(<MPD\b[^>]*>)", rf"\1<BaseURL>{base}</BaseURL>",
                          text, count=1)
    if not count:
        raise RuntimeError("AEBN returned an unreadable stream manifest.")
    return text


def aebn_stream(url):
    """Return a local DASH manifest path that plays the whole AEBN movie."""
    movie_url, category = _aebn_movie_url(url)
    _downloader, Movie, CustomSession, _utils = _import_aebn()
    session = CustomSession(impersonate="chrome")
    session.timeout = 30
    session.headers.update({"User-Agent": _UA})
    try:
        movie = Movie(movie_url, session)
        delivery = session.post(
            f"https://{category}.aebn.com/{category}/deliver",
            headers={"content-type": "application/x-www-form-urlencoded"},
            data=f"movieId={movie.movie_id}&isPreview=true&format=DASH",
        ).json()
        manifest_url = delivery["url"]
        manifest = session.get(manifest_url).content
    finally:
        session.close()
    text = _aebn_full_manifest(
        manifest, manifest_url.rsplit("/", 1)[0], movie.total_duration_seconds)
    # One file per movie, overwritten on each play, so nothing piles up.
    path = os.path.join(tempfile.gettempdir(),
                        f"blinddl-aebn-{movie.movie_id}.mpd")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def _inspect_aebn(url):
    url, category = _aebn_movie_url(url)
    _downloader, Movie, CustomSession, _utils = _import_aebn()
    session = CustomSession(impersonate="chrome")
    session.timeout = 30
    session.headers.update({
        "User-Agent": _UA,
        "Connection": "keep-alive",
    })
    try:
        movie = Movie(url, session)
        performers = ", ".join(str(name) for name in movie.performers or () if name)
        title = movie.title
        movie_id = movie.movie_id
        duration = movie.total_duration_seconds
    finally:
        session.close()
    item = {
        "id": f"adult:aebn:{movie_id}",
        "kind": "adult",
        "provider": "aebn",
        "title": title,
        "artist": performers,
        "source": "AEBN",
        "duration_s": duration,
        "file_size": "",
        "url": url,
        "adult_category": category,
    }
    return [item], item["title"]


def _thegay_video_id(url):
    """Return the public TheGay video ID, rejecting non-video site pages."""
    parsed = urlparse(url)
    if not _host_matches(parsed.hostname, ("thegay.com",)):
        raise ValueError("TheGay URL must use thegay.com.")
    match = _THEGAY_VIDEO_PATH.fullmatch(parsed.path)
    if match is None:
        raise ValueError("TheGay support requires a /videos/<id>/<title>/ URL.")
    return match.group(1)


def _decode_thegay_video_url(value):
    """Decode the custom base-64-style URL returned by TheGay's player API."""
    if not isinstance(value, str) or not value:
        raise RuntimeError("TheGay did not return a media URL.")
    if len(value) % 4:
        raise RuntimeError("TheGay returned a malformed media URL.")
    try:
        decoded = bytearray()
        for index in range(0, len(value), 4):
            first, second, third, fourth = (
                _THEGAY_URL_ALPHABET.index(character)
                for character in value[index:index + 4]
            )
            decoded.append((first << 2) | (second >> 4))
            if third != 64:
                decoded.append(((second & 15) << 4) | (third >> 2))
            if fourth != 64:
                decoded.append(((third & 3) << 6) | fourth)
    except ValueError as exc:
        raise RuntimeError("TheGay returned an invalid media URL.") from exc
    return unquote(decoded.decode("latin-1"))


def _inspect_thegay(url):
    """Resolve a public TheGay page through its documented player endpoint."""
    video_id = _thegay_video_id(url)
    response = requests.get(
        "https://thegay.com/api/videofile.php",
        params={"video_id": video_id, "lifetime": 86400},
        headers={"Referer": url, "User-Agent": _UA},
        timeout=30,
    )
    response.raise_for_status()
    streams = response.json()
    if not isinstance(streams, list) or not streams:
        raise RuntimeError("TheGay returned no downloadable media.")
    encoded_url = next(
        (stream.get("video_url") for stream in streams
         if isinstance(stream, dict) and stream.get("video_url")),
        None,
    )
    direct_url = _decode_thegay_video_url(encoded_url)
    direct_url = urljoin("https://thegay.com/", direct_url)
    if urlparse(direct_url).scheme != "https":
        raise RuntimeError("TheGay returned an unsafe media URL.")

    title = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]
    title = html.unescape(title.replace("-", " ")).strip().title()
    item = {
        "id": f"adult:thegay:{video_id}",
        "kind": "adult",
        "provider": "thegay",
        "title": title or f"TheGay video {video_id}",
        "artist": "",
        "source": "TheGay",
        "duration_s": None,
        "file_size": "",
        "url": url,
        "direct_url": direct_url,
        "referer": url,
        "adult_category": CONTENT_GAY,
    }
    return [item], item["title"]


def _import_provider(provider):
    if importlib.util.find_spec(provider.module) is None:
        raise RuntimeError(
            f"{provider.label} support is not installed. "
            "Reinstall blindDL to restore its bundled adult providers."
        )
    try:
        base_api = importlib.import_module("base_api")
        if provider.key == "porngo" and not hasattr(base_api, "setup_logger"):
            # The archived Porngo 1.4.2 package imports the old public name.
            # Active APIs require eaf_base_api 3.x, where it was renamed.
            from base_api.modules.logger import configure_app_logging

            def setup_logger(name=None, log_file=None, level=None,
                             http_ip=None, http_port=None):
                logger = configure_app_logging(
                    logger_name=name, log_file=log_file,
                    level=level if level is not None else 20,
                    http_ip=http_ip, http_port=http_port,
                )
                logger.disabled = True
                return logger

            base_api.setup_logger = setup_logger
            errors = importlib.import_module("base_api.modules.errors")
            if not hasattr(errors, "NetworkingError"):
                errors.NetworkingError = errors.NetworkRequestError
        previous_disable = logging.root.manager.disable
        logging.disable(logging.CRITICAL)
        try:
            module = importlib.import_module(provider.module)
            client = module.Client(core=base_api.BaseCore())
        finally:
            logging.disable(previous_disable)
    except ImportError as exc:
        raise RuntimeError(
            f"{provider.label} provider could not load: {exc}"
        ) from exc
    for name in list(logging.Logger.manager.loggerDict):
        if name == provider.module or name.startswith(provider.module + "."):
            logging.getLogger(name).setLevel(logging.CRITICAL)
    # eaf_base_api uses these non-package logger names for iterator failures
    # and networking. Errors are returned through blindDL instead of being
    # printed to a screen-reader user's console.
    for name in ("helper.iterator", "BASE API - [BaseCore]"):
        logging.getLogger(name).disabled = True
    for obj in (client, getattr(client, "core", None)):
        logger = getattr(obj, "logger", None)
        if isinstance(logger, logging.Logger):
            logger.setLevel(logging.CRITICAL)
    return module, client


def _unwrap(result):
    # eaf_base_api 4.x ScrapeResult carries a loaded ``item`` and exposes
    # ``succeeded``; older releases used ``is_success`` and ``video``.
    if hasattr(result, "succeeded") and hasattr(result, "item"):
        return result.item if result.succeeded else None
    if hasattr(result, "is_success"):
        return result.video if result.is_success else None
    return result


def _first_attr(obj, *names):
    for name in names:
        try:
            value = (
                obj.get(name) if isinstance(obj, dict)
                else getattr(obj, name)
            )
        except Exception:  # noqa: BLE001 - third-party lazy properties can fail
            continue
        if inspect.isawaitable(value):
            # Some upstream models expose async metadata properties. Search
            # normalization is intentionally side-effect free, so skip them
            # and close bare coroutine objects to avoid RuntimeWarning noise.
            if inspect.iscoroutine(value):
                value.close()
            continue
        if callable(value):
            continue
        if value not in (None, "", [], ()):  # keep zero out of metadata text
            return value
    return None


def _duration_seconds(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().lower()
    if text.isdigit():
        return int(text)
    parts = text.split(":")
    if len(parts) in (2, 3) and all(part.isdigit() for part in parts):
        total = 0
        for part in parts:
            total = total * 60 + int(part)
        return total
    match = re.search(r"([\d.]+)\s*(?:min|minute)", text)
    if match:
        return int(float(match.group(1)) * 60)
    match = re.search(r"([\d.]+)\s*(?:sec|second)", text)
    if match:
        return int(float(match.group(1)))
    return None


def _performer_names(value):
    """Filter a performer list to entries that look like person names.

    Some provider extractors grab every ``click-trigger`` link on a page, so
    their ``pornstars`` field mixes navigation labels, tags, and page text
    with the actual performers.  Real performer names on these catalogs are
    multi-word with every word capitalized; everything else is dropped.
    """
    names = []
    seen = set()
    for entry in value:
        text = str(entry).strip()
        if not text or text in seen:
            continue
        words = text.split()
        if len(words) < 2:
            continue
        if all(word.isupper() for word in words):
            continue
        if any(not word[0].isupper() for word in words):
            continue
        if any(not all(ch.isalpha() or ch in "'-." for ch in word)
               for word in words):
            continue
        seen.add(text)
        names.append(text)
    return ", ".join(names)


def _normalize(provider, media):
    if media is None:
        return None
    url = _first_attr(media, "url", "webpage_url", "embed_url") or ""
    title = _first_attr(media, "title", "name") or "Unknown title"
    artist = _first_attr(
        media, "author_name", "uploader", "author", "uploader_name",
        "pornstar", "pornstars", "actors", "models",
    ) or ""
    if isinstance(artist, (list, tuple, set)):
        artist = _performer_names(artist)
    duration = _first_attr(
        media, "duration", "length_seconds", "length_sec", "video_duration",
        "length",
    )
    media_id = _first_attr(media, "video_id", "id", "key") or url
    content_values = []
    for name in ("keywords", "tags", "categories", "pornstars_urls",
                 "author_link"):
        value = _first_attr(media, name)
        if isinstance(value, dict):
            content_values.extend(str(key) for key in value)
            content_values.extend(str(child) for child in value.values())
        elif isinstance(value, (list, tuple, set)):
            content_values.extend(str(child) for child in value if child)
        elif value:
            content_values.append(str(value))
    content_tags = ", ".join(content_values)
    if not url:
        return None
    return {
        "id": f"adult:{provider.key}:{media_id}",
        "kind": "adult",
        "provider": provider.key,
        "title": str(title),
        "artist": str(artist),
        "source": provider.label,
        "duration_s": _duration_seconds(duration),
        "file_size": "",
        "url": str(url),
        "content_tags": str(content_tags),
    }


_RANK_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_PROMOTION_PATTERN = re.compile(
    r"(?ix)\b(?:telegram|whats?app|onlyfans|link\s+in\s+bio|"
    r"subscribe|follow\s+me|live\s+cam(?:s)?|free\s+sign\s*up|"
    r"download\s+now)\b"
)


def _adult_relevance_score(query, item):
    """Return a conservative best-match score for an adult search row.

    Provider relevance is useful within one catalogue but not comparable
    between sites.  The user-facing Best match order consequently favours the
    requested words in a title or verified performer name.  Tags are only a
    weak signal: spam pages commonly stuff them with unrelated search terms.
    Obvious off-site promotion and very long keyword titles are demoted, never
    hidden, so a result remains available if that is what the user wanted.
    """
    words = tuple(dict.fromkeys(
        word.casefold() for word in _RANK_WORD.findall(str(query))
        if len(word) > 1
    ))
    if not words:
        return 0.0
    title = str(item.get("title") or "").casefold()
    artist = str(item.get("artist") or "").casefold()
    tags = str(item.get("content_tags") or "").casefold()
    title_words = set(_RANK_WORD.findall(title))
    artist_words = set(_RANK_WORD.findall(artist))
    tag_words = set(_RANK_WORD.findall(tags))

    score = 0.0
    if " ".join(words) in title:
        score += 50.0
    for word in words:
        if word in title_words:
            score += 25.0
        elif word in artist_words:
            score += 12.0
        elif word in tag_words:
            # Tags are deliberately much weaker than title/performer text.
            score += 2.0

    # Results with a long title are often scraped keyword lists.  Promotion
    # markers identify the particularly unhelpful subset without making any
    # claim about the site's legitimacy.
    score -= min(30.0, max(0, len(title_words) - 18) * 1.5)
    if _PROMOTION_PATTERN.search(title):
        score -= 30.0
    if title and sum(char.isupper() for char in title) > 12:
        letters = sum(char.isalpha() for char in title)
        if letters and sum(char.isupper() for char in title) / letters > 0.8:
            score -= 10.0
    return score


def _rank_search_results(items, query, order):
    """Attach cross-provider Best match scores without changing other orders."""
    if search_order.normalize(order) != ORDER_RELEVANCE:
        return items
    for item in items:
        item["score"] = _adult_relevance_score(query, item)
    return items


# Every field name :func:`_normalize` reads.  The 4.x provider models load
# these lazily, so they are requested before normalization and any name a
# particular provider does not define is skipped.
_NORMALIZE_FIELDS = (
    "title", "name", "duration", "length", "length_seconds", "length_sec",
    "video_duration", "author_name", "uploader", "author", "uploader_name",
    "pornstar", "pornstars", "actors", "models", "video_id", "id", "key",
    "keywords", "tags", "categories", "pornstars_urls", "author_link",
)


async def _load_normalize_fields(media):
    """Load the BaseMedia fields blindDL normalizes, tolerantly.

    The 4.x provider models fetch metadata lazily, so reading an unrequested
    field raises ``DataNotLoadedError``.  Most providers already load ``title``
    (and with it the rest of their source) inside the iterator, which makes
    this a no-op; it fills any remaining gaps and degrades gracefully when a
    provider exposes no ``get_field``.
    """
    get_field = getattr(media, "get_field", None)
    if not callable(get_field):
        return
    for name in _NORMALIZE_FIELDS:
        try:
            await get_field(name)
        except Exception:  # noqa: BLE001 - unknown or failing fields are skipped
            continue


def _matches_content_category(item, category):
    """Enforce category boundaries when a site's own feed is imprecise."""
    if category != CONTENT_GAY:
        return True
    url_path = urlparse(str(item.get("url", ""))).path
    named = " ".join((
        str(item.get("title", "")), str(item.get("artist", "")),
    ))
    searchable = " ".join((
        named, str(item.get("content_tags", "")), url_path,
    ))
    if (_TRANS_RESULT_PATTERN.search(searchable)
            or _BISEXUAL_RESULT_PATTERN.search(searchable)
            or _FEMALE_RESULT_PATTERN.search(searchable)
            or _FEMALE_TITLE_PATTERN.search(named)):
        return False
    if item.get("provider") in _TRUSTED_GAY_CATALOGS:
        return True
    return _GAY_MALE_RESULT_PATTERN.search(searchable) is not None


def _search_parameters(provider, query, category, order=ORDER_RELEVANCE):
    """Return a category-aware query and provider keyword arguments."""
    if category not in CONTENT_CATEGORIES:
        raise ValueError(f"Unknown adult content category: {category}")
    kwargs = dict(provider.search_kwargs)
    native_filter = False
    order = search_order.normalize(order)

    # XNXX supports category paths for every content choice. Its wrapper's
    # Mode enum omits these paths, but the public method accepts strings and
    # forwards them to /search/<mode>/<query>.
    if provider.key == "xnxx":
        kwargs["mode"] = XNXX_CONTENT_MODES[category]
        native_filter = True

    # EPorner can distinguish its default catalog from gay-only content while
    # retaining the user's text query. Its category-browse method also lists
    # lesbian, bisexual, and trans categories, but cannot combine them with a
    # text query, so those categories continue through the query fallback.
    if provider.key == "eporner":
        kwargs["sorting_gay"] = {
            CONTENT_STRAIGHT: "0",
            CONTENT_GAY: "2",
            CONTENT_LESBIAN: "0",
            CONTENT_BISEXUAL: "1",
            CONTENT_TRANS: "1",
        }[category]

        native_filter = category in (CONTENT_STRAIGHT, CONTENT_GAY)

    # xHamster exposes lesbian as a query-compatible native category. Its
    # other orientation categories are not accepted by the installed API.
    if provider.key == "xhamster":
        if category == CONTENT_LESBIAN:
            kwargs["category"] = "lesbian"
            native_filter = True
        elif category in (CONTENT_GAY, CONTENT_TRANS):
            native_filter = True

    # ThisVid calls its two query-compatible top-level catalogs female and
    # male, while labeling them Straight and Gay in the page UI. Lesbian and
    # trans queries remain on the female catalog with an explicit term;
    # bisexual can span both catalogs and therefore uses the general search.
    if provider.key == "thisvid" and category in (
            CONTENT_STRAIGHT, CONTENT_GAY):
        native_filter = True

    # Gay-only catalogs already filter by orientation, so their own video
    # search is the category filter and should receive the user's terms
    # unchanged.
    if provider.key in _GAY_ONLY_CATALOGS:
        native_filter = True

    # The site's own sort, where it has one. It goes on last so a provider
    # note above can never be overwritten by it, and keep_original_order
    # travels with it: several of these wrappers fetch their pages
    # concurrently and hand back whichever finished first unless told not
    # to, which would shuffle the very ordering just asked for.
    sort = PROVIDER_SORTS.get(provider.key, {}).get(order)
    if sort:
        kwargs.update(sort)
        kwargs["keep_original_order"] = True

    # Straight is the default orientation on tube sites, so appending the
    # "straight" term only drags in lesbian "straight girl" titles and buries
    # the user's terms.  The other orientation terms stay, because they are
    # what pulls in-category results out of a site's relevance ranking.
    term = CONTENT_QUERY_TERMS[category]
    words = set(re.findall(r"[a-z]+", query.casefold()))
    categorized_query = query
    if (category != CONTENT_STRAIGHT and not native_filter
            and term not in words):
        categorized_query = f"{query} {term}"
    return categorized_query, kwargs


def _supported_search_kwargs(method, kwargs):
    """Adapt settings across the old and current unofficial API releases."""
    try:
        parameters = inspect.signature(method).parameters
    except (TypeError, ValueError):
        return kwargs
    if any(parameter.kind is inspect.Parameter.VAR_KEYWORD
           for parameter in parameters.values()):
        return kwargs
    return {key: value for key, value in kwargs.items() if key in parameters}


def _iterator_config(method, module=None):
    """Bound nested work while all top-level providers run concurrently."""
    try:
        parameters = inspect.signature(method).parameters
    except (TypeError, ValueError):
        return None
    if "iterator_config" not in parameters:
        return None
    try:
        from base_api.modules.config import IteratorConfig
    except ImportError:
        return None
    # Load the metadata blindDL normalizes inside the iterator, where the
    # provider's item tasks fetch concurrently, instead of field-by-field in
    # blindDL's single-threaded drain loop.  The field list is intersected
    # with the provider's own Video model so an unknown name can never fail
    # an item; ``title`` is requested even when the model cannot be
    # introspected because every current provider declares it.  A modest item
    # concurrency lets those per-item loads overlap instead of serializing a
    # 200-result page; the ordered buffer still yields them in page order.
    load_fields = ("title",)
    constructor = getattr(module, "Video", None) if module is not None else None
    if constructor is not None:
        try:
            model_fields = {f.name for f in fields(constructor)}
        except TypeError:
            model_fields = set()
        load_fields = tuple(
            name for name in _NORMALIZE_FIELDS if name in model_fields)
    try:
        return IteratorConfig(
            max_page_concurrency=1,
            max_item_concurrency=6,
            order="original",
            load_specific_fields=load_fields,
        )
    except TypeError:
        # Older base-api releases have no load_specific_fields option.
        return IteratorConfig(
            max_page_concurrency=1,
            max_item_concurrency=6,
            order="original",
        )


def _search_eporner(query, category, order):
    """Search EPorner's public JSON API.

    Its wrapper still calls the pre-2026 base-api iterator signature and
    currently fails before making a request. The JSON endpoint is the same
    endpoint that wrapper targets and already contains the metadata needed by
    the results list.
    """
    provider = PROVIDERS["eporner"]
    categorized_query, kwargs = _search_parameters(
        provider, query, category, order)
    response = requests.get(
        "https://www.eporner.com/api/v2/video/search/",
        params={
            "query": categorized_query,
            "per_page": kwargs["per_page"],
            "page": 1,
            "thumbsize": "medium",
            "order": kwargs["sorting_order"],
            "gay": kwargs["sorting_gay"],
            "lq": kwargs["sorting_low_quality"],
            "format": "json",
        },
        headers={"User-Agent": _UA},
        timeout=30,
    )
    response.raise_for_status()
    items = []
    for media in response.json().get("videos", ()):
        item = _normalize(provider, media)
        if item:
            item["adult_category"] = category
            items.append(item)
        if len(items) >= MAX_RESULTS_PER_SITE:
            break
    return items


async def _collect_search(provider, query, stop, category=CONTENT_STRAIGHT,
                          order=ORDER_RELEVANCE):
    if provider.key == "eporner":
        return await asyncio.to_thread(
            _search_eporner, query, category, order)
    if provider.key == "thisvid":
        return await asyncio.to_thread(_search_thisvid, query, category)
    if provider.key == "thegay":
        return await asyncio.to_thread(_search_thegay, query, category)
    if provider.key == "aebn":
        return await asyncio.to_thread(_search_aebn, query, category)
    if provider.key in _GAY_CATALOG_SEARCH:
        return await asyncio.to_thread(
            _search_gay_catalog, provider.key, query, category)
    if provider.key == "mymusclevideo":
        return await asyncio.to_thread(
            _search_mymusclevideo, query, category)
    if provider.key == "xhamster":
        return await asyncio.to_thread(
            _search_xhamster_fallback, query, category, order)
    _module, client = _import_provider(provider)
    method = getattr(client, provider.search_method)
    categorized_query, kwargs = _search_parameters(
        provider, query, category, order)
    kwargs = _supported_search_kwargs(method, kwargs)
    iterator_config = _iterator_config(method, _module)
    if iterator_config is not None:
        kwargs["iterator_config"] = iterator_config
    results = method(categorized_query, **kwargs)
    if inspect.isawaitable(results):
        results = await results
    items = []
    if hasattr(results, "__aiter__"):
        async for result in results:
            if stop is not None and stop.is_set():
                break
            media = _unwrap(result)
            if media is not None:
                await _load_normalize_fields(media)
            item = _normalize(provider, media)
            if item:
                item["adult_category"] = category
                items.append(item)
            if len(items) >= MAX_RESULTS_PER_SITE:
                break
    else:
        for result in results or ():
            item = _normalize(provider, _unwrap(result))
            if item:
                item["adult_category"] = category
                items.append(item)
            if len(items) >= MAX_RESULTS_PER_SITE:
                break
    return items


def search(query, timeout_s=30.0, on_site=None, stop=None, sources=None,
           category=CONTENT_STRAIGHT, order=ORDER_RELEVANCE):
    """Search selected API providers concurrently.

    Returns ``(items, answered, asked)`` with the same contract as
    :func:`musicdl_backend.search`.  Slow sites may report later through
    ``on_site``. Every selected provider starts immediately; each wrapper walks
    its result pages one at a time until it has MAX_RESULTS_PER_SITE.

    ``order`` is one of :mod:`search_order`'s constants.  A provider whose
    own search cannot sort that way returns its relevance ranking, and these
    results carry no view count or upload date to reorder them by
    afterwards, so :func:`supports_order` is the only honest answer about
    which sites obeyed.
    """
    order = search_order.normalize(order)
    keys = enabled_sources(()) if sources is None else list(sources)
    keys = [
        key for key in keys
        if (not PROVIDERS[key].search_categories
            or category in PROVIDERS[key].search_categories)
    ]
    found = {}
    found_lock = threading.Lock()

    def search_one(key):
        provider = PROVIDERS[key]
        if stop is not None and stop.is_set():
            return
        try:
            with _silence_provider_logging():
                items = asyncio.run(
                    _collect_search(provider, query, stop, category,
                                    order))
            items = [
                item for item in items
                if _matches_content_category(item, category)
            ]
            items = _rank_search_results(items, query, order)
        except Exception:  # noqa: BLE001 - one provider cannot kill the rest
            items = []
        with found_lock:
            found[key] = items
        if on_site is not None and (stop is None or not stop.is_set()):
            try:
                on_site(provider.label, items)
            except Exception:  # noqa: BLE001 - callback failure is not provider failure
                pass

    threads = []
    for key in keys:
        thread = threading.Thread(
            target=search_one, args=(key,), daemon=True,
            name=f"adult-search-{key}",
        )
        thread.start()
        threads.append(thread)

    deadline = time.monotonic() + float(timeout_s)
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))

    with found_lock:
        answered = dict(found)
    items = []
    for key in keys:
        items.extend(answered.get(key, ()))
    return (
        items,
        [PROVIDERS[key].label for key in keys if key in answered],
        [PROVIDERS[key].label for key in keys],
    )


def inspect_url(url, config=None):
    """Resolve a supported adult URL into normalized queue items and title."""
    if is_boyfriendtv_url(url):
        item = _inspect_boyfriendtv(url)
        return [item], item["title"]
    provider = provider_for_url(url)
    if provider is None:
        raise ValueError(f"No adult API is registered for: {url}")
    if provider.download_style == "creator":
        return creator_backend.inspect_url(url, config=config)
    if provider.download_style == "aebn":
        return _inspect_aebn(url)
    if provider.download_style == "thegay":
        return _inspect_thegay(url)
    if provider.download_style == "ytdlp":
        browser = config["cookies_from_browser"] if config is not None else ""
        cookies_file = config.get("cookies_file") if config is not None else ""
        if (provider.key == "mymusclevideo"
                and _is_mymusclevideo_playlist_url(url)):
            return _inspect_mymusclevideo_playlist(
                url, cookies_from_browser=browser, cookies_file=cookies_file)
        if provider.key == "thisvid" and _thisvid_playlist_parts(url):
            return _inspect_thisvid_playlist(
                url, cookies_from_browser=browser, cookies_file=cookies_file)
        extracted, title = ytdlp_backend.extract_flat(
            url, cookies_from_browser=browser, cookies_file=cookies_file,
            fix_stream=stream_fix_for(provider.key))
        items = []
        for entry in extracted:
            items.append({
                "id": f"adult:{provider.key}:{entry['id']}",
                "kind": "adult",
                "provider": provider.key,
                "title": entry["title"],
                "artist": entry.get("uploader", ""),
                "source": provider.label,
                "duration_s": entry.get("duration"),
                "file_size": "",
                "url": entry["url"],
                "cookies_from_browser": browser,
                "cookies_file": cookies_file,
            })
        if not items:
            raise RuntimeError(f"{provider.label} returned no downloadable media.")
        return items, title

    async def resolve():
        _module, client = _import_provider(provider)
        if provider.download_style == "pin":
            return await client.get_pin(url)
        media = await client.get_video(url)
        await _load_normalize_fields(media)
        return media

    with _silence_provider_logging():
        item = _normalize(provider, asyncio.run(resolve()))
    if item is None:
        raise RuntimeError(f"{provider.label} returned no downloadable media.")
    return [item], item["title"]


def _json_objects_after(pattern, text):
    decoder = json.JSONDecoder()
    for match in re.finditer(pattern, text, re.IGNORECASE):
        start = text.find("{", match.end())
        if start < 0:
            continue
        try:
            value, _end = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            yield value


def _media_definitions(value):
    found = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ("mediaDefinitions", "hlsData"):
                found.extend(_media_definitions(child))
            elif isinstance(child, (dict, list)):
                found.extend(_media_definitions(child))
        if any(key in value for key in ("videoUrl", "video_url", "url")):
            found.append(value)
    elif isinstance(value, list):
        for child in value:
            if isinstance(child, str):
                found.append({"videoUrl": child})
            else:
                found.extend(_media_definitions(child))
    return found


def _quality(definition):
    value = definition.get("quality") or definition.get("height") or 0
    match = re.search(r"\d{3,4}", str(value))
    return int(match.group()) if match else 0


def _inspect_boyfriendtv(url):
    response = requests.get(url, headers={"User-Agent": _UA}, timeout=30)
    response.raise_for_status()
    page = response.text
    definitions = []
    patterns = (
        r"(?:var\s+)?flashvars_\d+\s*=",
        r"(?:window\.)?__boyfriendtvPageData\s*=",
        r"(?:window\.)?__pornhubPageData\s*=",
    )
    for pattern in patterns:
        for value in _json_objects_after(pattern, page):
            definitions.extend(_media_definitions(value))

    # Page scripts occasionally expose only the literal media URL.
    unescaped = page.replace(r"\/", "/")
    for media_url in re.findall(
        r'https?://[^\s"\'<>]+?(?:\.m3u8|\.mp4)(?:\?[^\s"\'<>]*)?',
        unescaped,
        re.IGNORECASE,
    ):
        definitions.append({
            "videoUrl": html.unescape(media_url),
            "pageLiteral": True,
        })

    candidates = []
    for definition in definitions:
        media_url = (definition.get("videoUrl") or definition.get("video_url")
                     or definition.get("url"))
        if isinstance(media_url, list):
            media_url = media_url[0] if media_url else None
        if not media_url:
            continue
        media_url = html.unescape(str(media_url)).replace(r"\/", "/")
        lowered_url = media_url.lower()
        # The page contains MP4-looking thumbnails and recommendation
        # previews alongside the player source.  Neither is downloadable as
        # the current video; in particular, thumbnail URLs return HTTP 404.
        if "/thumbs/" in lowered_url or "/pv_" in lowered_url:
            continue
        is_hls = (
            str(definition.get("format") or "").lower() == "hls"
            or ".m3u8" in lowered_url
            or "media=hls4a" in lowered_url
        )
        priority = _quality(definition)
        if "media=hls4a" in lowered_url:
            priority += 100_000
        elif is_hls:
            priority += 80_000
        elif not definition.get("pageLiteral"):
            priority += 40_000
        candidates.append((
            priority,
            urljoin(url, media_url),
        ))
    if not candidates:
        raise RuntimeError("BoyfriendTV exposed no MP4 or HLS stream on this page.")
    candidates.sort(key=lambda pair: pair[0], reverse=True)

    title_match = re.search(
        r'<meta[^>]+(?:property|name)=["\'](?:og:title|twitter:title)["\']'
        r'[^>]+content=["\']([^"\']+)', page, re.IGNORECASE,
    )
    if not title_match:
        title_match = re.search(r"<title[^>]*>(.*?)</title>", page,
                                re.IGNORECASE | re.DOTALL)
    title = html.unescape(title_match.group(1)).strip() if title_match else url
    return {
        "id": f"adult:{BOYFRIEND_KEY}:{url}",
        "kind": "adult",
        "provider": BOYFRIEND_KEY,
        "title": title,
        "artist": "",
        "source": BOYFRIEND_LABEL,
        "duration_s": None,
        "file_size": "",
        "url": url,
        "direct_url": candidates[0][1],
        "referer": url,
    }


def _download_aebn(payload, out_dir, progress_cb=None, cancel_event=None):
    """Run the MIT-licensed AEBN downloader without console/file logging."""
    if cancel_event is not None and cancel_event.is_set():
        raise ytdlp_backend.DownloadCancelled()
    movie_url, _category = _aebn_movie_url(payload["url"])
    Downloader, _movie, _session, aebn_utils = _import_aebn()
    callback_lock = threading.Lock()

    class AccessibleDownloader(Downloader):
        def _init_new_session(self, use_proxies=True):
            super()._init_new_session(use_proxies)
            # aebndl seeds a domainless empty ageGated cookie. curl_cffi
            # 0.17 sends it ahead of the movie page's per-domain "true" one,
            # and AEBN then answers with its age-verification gate.
            self.session.cookies.set("ageGated", "true")

        def _process_manifest(self, scraped_movie, requires_scene_boundaries):
            super()._process_manifest(scraped_movie, requires_scene_boundaries)
            start = self.start_segment or 0
            end = self.end_segment or self.manifest.total_number_of_data_segments
            stream_count = 1 if self.target_stream else 2
            self._blinddl_total = max(1, end - start) * stream_count
            self._blinddl_completed = 0

        def _download_segment(self, stream, segment_number=None):
            if cancel_event is not None and cancel_event.is_set():
                return None
            result = super()._download_segment(stream, segment_number)
            if segment_number is not None and progress_cb is not None:
                with callback_lock:
                    self._blinddl_completed += 1
                    current = self._blinddl_completed
                progress_cb({
                    "status": "downloading",
                    "downloaded_bytes": current,
                    "total_bytes": self._blinddl_total,
                })
            return result

    # Upstream creates a working-directory log file and replaces
    # sys.excepthook in Downloader.__init__. A quiet constructor keeps the GUI
    # accessible and avoids global process changes. The lock makes that brief
    # module-level substitution safe with concurrent downloads.
    # aebndl passes log_level by keyword; accept either form.
    def quiet_logger(name, log_level=None):
        logger = logging.Logger(f"blinddl.aebn.{name}", logging.CRITICAL)
        logger.addHandler(logging.NullHandler())
        return logger

    os.makedirs(out_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".blinddl-aebn-", dir=out_dir) as work_dir:
        with _aebn_init_lock:
            original_new_logger = aebn_utils.new_logger
            aebn_utils.new_logger = quiet_logger
            try:
                downloader = AccessibleDownloader(
                    url=movie_url,
                    output_dir=out_dir,
                    work_dir=work_dir,
                    target_height=payload.get("target_height"),
                    start_segment=payload.get("start_segment", 0),
                    end_segment=payload.get("end_segment"),
                    no_metadata=True,
                    keep_logs=True,
                    show_progress=False,
                    log_level="CRITICAL",
                )
            finally:
                aebn_utils.new_logger = original_new_logger
        try:
            downloader.run()
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise ytdlp_backend.DownloadCancelled() from exc
            raise
        finally:
            session = getattr(downloader, "session", None)
            if session is not None:
                session.close()
    if cancel_event is not None and cancel_event.is_set():
        raise ytdlp_backend.DownloadCancelled()


def download(payload, out_dir, progress_cb=None, cancel_event=None,
             video_format="mp4"):
    """Download a normalized adult item with progress and cancellation.

    video_format only reaches the providers that go through yt-dlp; the
    others hand back a finished file that is already in its own container.
    """
    provider_key = payload["provider"]
    if provider_key == BOYFRIEND_KEY:
        return ytdlp_backend.download(
            payload["direct_url"], out_dir, audio_only=False,
            video_format=video_format,
            progress_cb=progress_cb, cancel_event=cancel_event,
            http_headers={"Referer": payload["referer"], "User-Agent": _UA},
        )
        return
    provider = PROVIDERS[provider_key]
    if provider.download_style == "thegay":
        return ytdlp_backend.download(
            payload["direct_url"], out_dir, audio_only=False,
            video_format=video_format, progress_cb=progress_cb,
            cancel_event=cancel_event,
            http_headers={"Referer": payload["referer"], "User-Agent": _UA},
        )
    if provider.download_style == "creator":
        return creator_backend.download(
            payload, out_dir, progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
        return
    if provider.download_style == "aebn":
        return _download_aebn(
            payload, out_dir, progress_cb=progress_cb,
            cancel_event=cancel_event,
        )
        return
    if provider.download_style == "ytdlp":
        return ytdlp_backend.download(
            payload["url"], out_dir, audio_only=False,
            video_format=video_format,
            progress_cb=progress_cb, cancel_event=cancel_event,
            cookies_from_browser=payload.get("cookies_from_browser"),
            cookies_file=payload.get("cookies_file"),
            fix_stream=stream_fix_for(provider_key),
        )
        return

    async def run():
        module, client = _import_provider(provider)
        if provider.download_style == "pin":
            media = await client.get_pin(payload["url"])
            result = await media.download(out_dir)
        else:
            media = await client.get_video(payload["url"])

            def callback(current, total):
                if progress_cb is not None:
                    progress_cb(current, total)

            if provider.download_style == "porngo":
                result = await media.download(
                    quality="720p", path=out_dir, callback=callback,
                    stop_event=cancel_event,
                )
            else:
                config_type = getattr(module, provider.config_class)
                config = config_type(
                    quality="best", path=out_dir, callback=callback,
                    stop_event=cancel_event,
                )
                if provider.download_style == "eporner":
                    result = await media.download(config, mode="best")
                elif provider.download_style == "spankbang":
                    result = await media.download(
                        configuration_hls=config, use_hls=True)
                else:
                    result = await media.download(config)
        if result is False:
            raise RuntimeError(f"{provider.label} could not download this item.")

    os.makedirs(out_dir, exist_ok=True)
    with _silence_provider_logging():
        asyncio.run(run())

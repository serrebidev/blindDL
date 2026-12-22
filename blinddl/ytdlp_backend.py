# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""yt-dlp backend: URL inspection, search, and downloading.

All functions are synchronous and meant to be called from worker threads.
Progress is reported through plain callbacks so the GUI layer can marshal
them onto the main thread.
"""

import os
import re
import tempfile
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import yt_dlp
from yt_dlp.cookies import CookieLoadError

from . import search_order, transcript, youtube_account, youtube_fast
from .search_order import ORDER_POPULAR, ORDER_RECENT, ORDER_RELEVANCE

# The audio_format / video_format value meaning "leave the file alone".
ORIGINAL_FORMAT = "original"

# yt-dlp's audio-quality scale runs 0 (best) to 10 (worst) and is remapped
# per encoder, so one number asks every lossy codec for its top VBR setting:
# -q:a 0 for LAME, which is V0, and the equivalent for AAC and Vorbis. It is
# ignored when the source already is the requested codec -- that stays a
# lossless copy -- and for FLAC and WAV, which have no lossy setting.
AUDIO_QUALITY = "0"

# Opus is the one lossy codec yt-dlp's scale does not cover, so it would fall
# to libopus's own default of roughly 96 kbps. ffmpeg's libopus encoder has
# no minrate/maxrate of its own -- it takes them and ignores them -- so the
# wanted 160-400 kbps band is set as an unconstrained VBR target in the
# middle of it, which is where real music then floats.
AUDIO_EXTRA_ARGS = {"opus": ("-vbr", "on", "-b:a", "256k")}

# Long-term-storage preset: HEVC at a visually near-transparent CRF, with the
# original audio copied across untouched. hvc1 is the tag Apple players need
# before they will open HEVC in MP4.
X265_ARGS = (
    "-c:v", "libx265", "-crf", "24", "-preset", "medium",
    "-tag:v", "hvc1", "-c:a", "copy",
)


# SponsorBlock categories blindDL offers to cut, as (label, category).
# music_offtopic is the one that matters most for audio: the talking and
# skits around the song in a music video.
SPONSORBLOCK_CATEGORIES = (
    ("Sponsors", "sponsor"),
    ("Unpaid or self promotion", "selfpromo"),
    ("Reminders to like and subscribe", "interaction"),
    ("Intros and intermissions", "intro"),
    ("Endcards and credits", "outro"),
    ("Previews and recaps", "preview"),
    ("Non-music parts of music videos", "music_offtopic"),
    ("Filler and tangents", "filler"),
)

# Containers yt-dlp's EmbedThumbnail can write cover art into. Anything
# else (WAV, AVI, a webm kept as it came) would fail the whole download.
THUMBNAIL_CONTAINERS = frozenset({"mp3", "m4a", "flac", "opus", "mp4", "mkv"})


def video_format_selector(max_height=0):
    """yt-dlp format string for a video download, capped at max_height."""
    if not max_height:
        return "bestvideo+bestaudio/best"
    cap = f"[height<={int(max_height)}]"
    return f"bestvideo{cap}+bestaudio/best{cap}/best"


def extra_postprocessors(final_ext, sponsorblock=(), embed_metadata=False):
    """SponsorBlock cutting and title/chapter/cover embedding, in run order.

    ``final_ext`` is the container the file ends up in, or None when the
    site's own container is kept and cannot be known in advance.
    SponsorBlock asks only about YouTube videos; other sites pass through.
    """
    processors = []
    categories = [c for c in sponsorblock or () if isinstance(c, str) and c]
    if categories:
        processors.append({
            "key": "SponsorBlock", "categories": categories,
            "when": "after_filter",
        })
        processors.append({
            "key": "ModifyChapters",
            "remove_sponsor_segments": categories,
        })
    # A kept original (final_ext None) is promised no ffmpeg pass at all.
    if embed_metadata and final_ext:
        processors.append({
            "key": "FFmpegMetadata", "add_chapters": True,
            "add_metadata": True,
        })
        if final_ext in THUMBNAIL_CONTAINERS:
            processors.append({"key": "EmbedThumbnail"})
    return processors


class DownloadCancelled(Exception):
    """Raised inside progress hooks when the user cancels a download."""


# The ``cookies_from_browser`` value that means "detect any installed
# browser", as opposed to one named browser. It is an explicit opt-in: a
# user who has not chosen it never has their browser read automatically.
AUTO_COOKIES = "auto"


def _cookie_attempts(cookies_from_browser, cookies_file):
    """Cookie options to try in order, ending with no cookies at all.

    The first attempt is what the user configured -- their cookies file when
    it still exists, otherwise their chosen browser. A browser named
    ``AUTO_COOKIES`` is the opt-in that automatically exports cookies from
    whichever installed browser has them. The last attempt always uses no
    cookies, so a bad or unset cookie choice degrades instead of failing the
    whole request with "failed to load cookies".
    """
    attempts = []
    if cookies_file and os.path.isfile(str(cookies_file)):
        attempts.append({"cookiefile": str(cookies_file)})
    elif cookies_from_browser and cookies_from_browser != AUTO_COOKIES:
        attempts.append({"cookiesfrombrowser": (str(cookies_from_browser),)})
    elif cookies_from_browser == AUTO_COOKIES:
        auto = _automatic_cookie_file()
        if auto:
            attempts.append(auto)
    attempts.append({})
    return attempts


class _TempCookieOpts(dict):
    """Cookie opts whose file is a temporary plaintext export to delete."""

    def __init__(self, path):
        super().__init__(cookiefile=path)
        self.temp_path = path


def _automatic_cookie_file():
    """Export a cookies.txt from an installed browser, without elevation.

    Returns a ``{"cookiefile": path}`` opts dict, or ``{}`` when no
    plain-text browser has cookies. App-bound (Chromium v20) browsers are
    skipped here: unwrapping them needs a UAC prompt, which must not appear
    silently while a URL is loading -- those users export once in Settings
    instead. Only reached after the user opted in via ``AUTO_COOKIES``.
    """
    try:
        from . import browser_cookies
    except ImportError:
        return {}
    descriptor, path = tempfile.mkstemp(
        prefix="blinddl_cookies_", suffix=".txt")
    os.close(descriptor)
    try:
        browser_cookies.export_cookies(path, elevate=False)
    except Exception:  # noqa: BLE001 - best effort; fall back to no cookies
        try:
            os.remove(path)
        except OSError:
            pass
        return {}
    return _TempCookieOpts(path)


def _with_cookie_fallback(cookies_from_browser, cookies_file, make_opts, run):
    """Run ``run(make_opts(cookie_opts))`` once per cookie attempt.

    ``make_opts`` folds one cookie attempt into a complete opts dict and
    ``run`` performs the yt-dlp operation on that dict, returning its result.
    A :class:`CookieLoadError` moves to the next attempt; every other
    exception propagates untouched.
    """
    attempts = _cookie_attempts(cookies_from_browser, cookies_file)
    last_error = None
    try:
        for cookie_opts in attempts:
            try:
                return run(make_opts(cookie_opts))
            except CookieLoadError as exc:
                last_error = exc
                continue
            except yt_dlp.utils.DownloadError as exc:
                # download() and resolve_stream() do not set ignoreerrors, so
                # yt-dlp's cookiejar catches the CookieLoadError and re-raises it
                # as a DownloadError prefixed with "ERROR:". Recognise that
                # wrapped form (its __context__ is the CookieLoadError) and treat
                # it like the direct error: move to the next cookie attempt.
                if isinstance(exc.__context__, CookieLoadError):
                    last_error = exc
                    continue
                raise
    finally:
        # An auto-exported cookies file is plaintext credentials on disk;
        # it must not outlive the operation it was exported for.
        for cookie_opts in attempts:
            temp_path = getattr(cookie_opts, "temp_path", "")
            if temp_path:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
    if last_error is not None:
        raise last_error
    raise RuntimeError(
        "unreachable: the no-cookies attempt cannot fail cookie loading")


def format_duration(seconds):
    if not seconds:
        return ""
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _entry_to_item(entry):
    url = entry.get("webpage_url") or entry.get("url") or ""
    # Flat playlist entries sometimes only carry a bare id.
    if url and not url.startswith("http") and entry.get("ie_key") == "Youtube":
        url = f"https://www.youtube.com/watch?v={url}"
    return {
        "id": str(entry.get("id") or url),
        "title": entry.get("title") or "Unknown title",
        "url": url,
        "duration": entry.get("duration"),
        "uploader": entry.get("uploader") or entry.get("channel") or "",
    }


MAX_NESTED_DEPTH = 3
# Search results and hashtag feeds are ranked, endless, and re-shuffle
# between visits, so only the top slice is worth listing.
RANKED_FEED_LIMIT = 100
# A subscription only needs a recent window. Asking yt-dlp to enumerate a
# prolific channel's complete history makes the Add dialog look as though it
# did nothing, and every later check repeats the same expensive crawl.
SUBSCRIPTION_FEED_LIMIT = 100
# How many results a YouTube search asks for.
SEARCH_COUNT = 200

_CHANNEL_ID_RE = re.compile(r"UC[\w-]{22}")
_PLAYLIST_ID_RE = re.compile(r"(?:PL|UU|LL|FL|OL|RD)[\w-]{10,}")
_RANKED_FEED_RE = re.compile(
    r"https?://[^/]*youtube\.com/(?:results\b|hashtag/)", re.IGNORECASE)
_HASHTAG_URL_RE = re.compile(
    r"https?://[^/]*youtube\.com/hashtag/([^/?#]+)", re.IGNORECASE)
_SEARCH_URL_RE = re.compile(
    r"https?://[^/]*youtube\.com/(?:results|search)\b", re.IGNORECASE)

# YouTube keeps the sort for a search in its `sp` parameter, which is a
# base64 protobuf rather than a word. Field 1 is the sort -- 2 is upload
# date, 3 is view count -- and the tail is the "videos only" filter yt-dlp's
# own ytsearch: prefix sends, kept so a search still returns videos rather
# than channels and playlists mixed in.
SEARCH_SORT_PARAMS = {
    ORDER_RECENT: "CAISAhAB8AEB",
    ORDER_POPULAR: "CAMSAhAB8AEB",
}
YOUTUBE_RESULTS_URL = "https://www.youtube.com/results"


def supports_order(order):
    """YouTube search sorts by upload date and by view count alike."""
    return search_order.normalize(order) in (ORDER_RELEVANCE, ORDER_RECENT,
                                             ORDER_POPULAR)


def search_url(query, order=ORDER_RELEVANCE):
    """A YouTube results URL for *query*, sorted the way *order* asks.

    Best match goes through yt-dlp's own ytsearch: prefix, which is what it
    is for. The other two need the real results page, because the prefix has
    no way to carry a sort.
    """
    sort = SEARCH_SORT_PARAMS.get(search_order.normalize(order))
    if not sort:
        return None
    return (f"{YOUTUBE_RESULTS_URL}?"
            f"{urlencode({'search_query': query, 'sp': sort})}")


def ordered_feed_url(url, order=ORDER_RELEVANCE):
    """Rewrite a ranked YouTube feed so it answers in *order*.

    Only search and hashtag feeds have an order to choose. A channel already
    publishes newest first and yt-dlp drops the sort parameters its Videos
    tab takes, and a playlist is in the order its owner put it in -- so both
    are returned untouched.

    A hashtag page takes no sort of its own, so it is asked as a search for
    that tag instead, which does. That is the same set of videos reached the
    way YouTube itself reaches it from the search box.
    """
    order = search_order.normalize(order)
    sort = SEARCH_SORT_PARAMS.get(order)
    if not sort or not url:
        return url

    hashtag = _HASHTAG_URL_RE.match(url)
    if hashtag:
        tag = hashtag.group(1).lstrip("#")
        return (f"{YOUTUBE_RESULTS_URL}?"
                f"{urlencode({'search_query': f'#{tag}', 'sp': sort})}")

    if _SEARCH_URL_RE.match(url):
        parts = urlparse(url)
        query = [(name, value) for name, value in parse_qsl(parts.query)
                 if name != "sp"]
        query.append(("sp", sort))
        return str(urlunparse(parts._replace(query=urlencode(query))))
    return url


def normalize_url(text):
    """Expand shorthand into something yt-dlp can open.

    Typing a full URL is awkward with a screen reader, so a channel handle
    ("@veritasium"), a hashtag ("#rimworld"), a bare channel or playlist id,
    or a scheme-less address are all accepted as subscription targets.
    """
    text = (text or "").strip()
    if not text or "://" in text:
        return text
    if text.startswith("@") and " " not in text:
        return f"https://www.youtube.com/{text}"
    if text.startswith("#") and " " not in text:
        return f"https://www.youtube.com/hashtag/{text[1:].lstrip('#')}"
    if _CHANNEL_ID_RE.fullmatch(text):
        return f"https://www.youtube.com/channel/{text}"
    if _PLAYLIST_ID_RE.fullmatch(text):
        return f"https://www.youtube.com/playlist?list={text}"
    if "." in text and " " not in text:
        return f"https://{text}"
    return text


def _iter_entries(entries, depth=MAX_NESTED_DEPTH):
    """Yield leaf entries, expanding nested containers as we go.

    A bare channel URL extracts as a playlist of tab playlists ("Videos",
    "Shorts", "Live"). Those tabs carry no URL of their own, so without this
    expansion a channel yields no items at all.
    """
    for entry in entries:
        if not entry:
            continue
        nested = entry.get("entries") if depth > 0 else None
        if nested is not None and entry.get("_type") in ("playlist",
                                                         "multi_video"):
            yield from _iter_entries(nested, depth - 1)
        else:
            yield entry


def extract_flat(url, cookies_from_browser=None, cookies_file=None,
                 limit=None, order=ORDER_RELEVANCE, fix_stream=None):
    """Inspect a URL without downloading.

    Returns (items, title): items is a list of normalized dicts (one entry
    for a single video, many for a playlist/channel/hashtag), title is the
    name of the video/playlist/channel itself. *limit* caps how many entries
    are listed; ranked feeds get a default cap so they stay responsive.

    *order* only reaches the feeds that have one to choose -- searches and
    hashtags. See ordered_feed_url.
    """
    # Subscriptions, Watch later, liked videos and history are read through
    # the google.com/device sign-in when there is one; yt-dlp can only reach
    # them with browser cookies.
    feed = youtube_account.feed_for(url)
    if feed and youtube_account.signed_in():
        return youtube_account.list_feed(feed, limit)
    url = ordered_feed_url(url, order)
    if limit is None and _RANKED_FEED_RE.match(url):
        limit = RANKED_FEED_LIMIT
    opts = {
        # "in_playlist" (rather than True) resolves the URL itself before
        # flattening, so a watch?v=...&list=... link expands to its playlist
        # and a channel expands to its tabs instead of coming back as a
        # single unusable redirect entry.
        "extract_flat": "in_playlist",
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "noplaylist": False,
    }
    if limit:
        opts["playlistend"] = int(limit)
    def run(opts_dict):
        with yt_dlp.YoutubeDL(opts_dict) as ydl:
            return ydl.extract_info(url, download=False)

    info = _with_cookie_fallback(
        cookies_from_browser, cookies_file,
        make_opts=lambda cookie_opts: {**opts, **cookie_opts},
        run=run,
    )
    if not info:
        raise RuntimeError(f"Could not extract any information from: {url}")
    if fix_stream is not None:
        fix_stream(info)
    title = info.get("title") or url
    entries = info.get("entries")
    if entries is not None:
        items = [_entry_to_item(e) for e in _iter_entries(entries)]
    else:
        items = [_entry_to_item(info)]
    seen = set()
    unique = []
    for item in items:
        # Channel tabs overlap: a premiere shows up under both Live and
        # Videos, and the picker should not list it twice.
        if not item["url"] or item["id"] in seen:
            continue
        seen.add(item["id"])
        unique.append(item)
    return unique, title


def search(query, count=SEARCH_COUNT, order=ORDER_RELEVANCE):
    """Search YouTube, sorted the way *order* asks.

    Best match uses yt-dlp's ytsearch extractor. The other two go to the
    results page with a sort parameter, since the extractor cannot carry
    one; *count* becomes the page cap there.
    """
    url = search_url(query, order)
    if url is None:
        items, _title = extract_flat(f"ytsearch{count}:{query}")
    else:
        items, _title = extract_flat(url, limit=count)
    return items


def resolve_stream(url, audio_only=False, cookies_from_browser=None,
                   cookies_file=None, http_headers=None, fix_stream=None):
    """Resolve *url* to one stream that a native media player can open.

    Video previews deliberately request a progressive format containing both
    audio and video. Native desktop players cannot combine yt-dlp's separate
    adaptive audio/video URLs themselves.
    """
    # A YouTube video's audio resolves in one app-client request instead of
    # a full yt-dlp extraction; anything that cannot falls through to it.
    if audio_only and fix_stream is None and not http_headers:
        fast = youtube_fast.audio_url(url)
        if fast:
            return fast

    # One progressive file, before any adaptive stream of the same audio.
    # A native player is handed a URL and left to open it: given Mixcloud's
    # DASH manifest -- which is what "bestaudio" alone selects there, since
    # yt-dlp ranks it highest -- it has segments to assemble and no
    # downloader to assemble them. Every site that publishes a plain HTTP
    # audio file has one selected here instead, and the sites whose best
    # audio is already served over https (YouTube, SoundCloud) resolve to
    # exactly what they resolved to before.
    primary_format = (
        "bestaudio[protocol=https]/bestaudio[protocol=http]/bestaudio/best"
        if audio_only else
        "best[protocol^=http][vcodec!=none][acodec!=none]/"
        "best[vcodec!=none][acodec!=none]/best"
    )
    # The second attempt has to ask for something the first one did not.
    # Audio used to retry with the identical selector, which cost a whole
    # second extraction -- JS challenge and all -- to fail exactly as it had
    # already failed. A site with no audio-only stream can still answer
    # "best", which is what that retry is for.
    fallback_format = "best"

    opts = {
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
    }
    if http_headers:
        opts["http_headers"] = dict(http_headers)

    attempts = [primary_format]
    if fallback_format != primary_format:
        attempts.append(fallback_format)

    def run(opts_dict):
        for attempt, fmt in enumerate(attempts):
            opts_dict["format"] = fmt
            try:
                with yt_dlp.YoutubeDL(opts_dict) as ydl:
                    return ydl.extract_info(url, download=False)
            except (yt_dlp.utils.DownloadError,
                    yt_dlp.utils.ExtractorError) as exc:
                if (attempt + 1 < len(attempts)
                        and "Requested format is not available" in str(exc)):
                    continue
                raise
        raise RuntimeError("No playable media stream was found.")

    info = _with_cookie_fallback(
        cookies_from_browser, cookies_file,
        make_opts=lambda cookie_opts: {**opts, **cookie_opts},
        run=run,
    )

    if not info:
        raise RuntimeError("No playable media stream was found.")
    entries = info.get("entries")
    if entries is not None:
        info = next((entry for entry in entries if entry), None)
    if not info:
        raise RuntimeError("No playable media stream was found.")
    if fix_stream is not None:
        fix_stream(info)
    stream_url = info.get("url")
    if not stream_url:
        requested = info.get("requested_downloads") or ()
        stream_url = next(
            (entry.get("url") for entry in requested if entry.get("url")),
            None,
        )
    if not stream_url:
        raise RuntimeError("The site did not expose a stream for playback.")
    return str(stream_url)


# Codec families as a sentence would name them, for the stream chooser.
# The first match wins, and a family that is not listed keeps its own name.
_CODEC_NAMES = (
    ("avc1", "H.264"), ("avc3", "H.264"), ("h264", "H.264"),
    ("hev1", "HEVC"), ("hvc1", "HEVC"), ("hevc", "HEVC"),
    ("vp09", "VP9"), ("vp9", "VP9"), ("vp8", "VP8"), ("av01", "AV1"),
    ("mp4a", "AAC"), ("opus", "Opus"), ("vorbis", "Vorbis"),
    ("mp3", "MP3"), ("flac", "FLAC"), ("alac", "ALAC"),
    ("ec-3", "Dolby Digital Plus"), ("ac-3", "Dolby Digital"),
    ("pcm", "PCM"),
)


def _codec_name(codec):
    """The codec as a sentence would name it, or "" when there is none."""
    codec = str(codec or "")
    if codec in ("", "none"):
        return ""
    for prefix, name in _CODEC_NAMES:
        if codec.startswith(prefix):
            return name
    # An unlisted codec still says something: its family name, which is the
    # part before the version dots (avc1.640028 would be AVC1).
    return codec.split(".")[0].upper()


def format_size(size, approximate=False):
    """A file size as it would be read out: "3 MB", "about 45 MB"."""
    if not size or float(size) <= 0:
        return ""
    value = float(size)
    if value >= 1024 ** 3:
        amount, unit = value / 1024 ** 3, "GB"
    elif value >= 1024 ** 2:
        amount, unit = value / 1024 ** 2, "MB"
    else:
        amount, unit = value / 1024, "KB"
    text = (f"{amount:.1f}".rstrip("0").rstrip(".") if amount < 100
            else f"{amount:.0f}")
    return f"{'about ' if approximate else ''}{text} {unit}"


def format_choice(fmt):
    """Describe one of a site's streams as a sentence.

    A stream list is a table nobody listening can see, so each stream is
    named by what it holds, in the words the thing itself would use:
    "720p MP4, H.264 with AAC, 1.2 Mbps, 45 MB". The short form goes on the
    download's own row, where it is one of many.
    """
    video = _codec_name(fmt.get("vcodec"))
    audio = _codec_name(fmt.get("acodec"))
    container = str(fmt.get("ext") or "").upper()
    height = fmt.get("height")
    if video and height:
        head = f"{int(height)}p {container}".strip()
    elif video:
        head = f"Video {container}".strip()
    elif audio:
        head = f"Audio only {container}".strip()
    else:
        head = f"Stream {container}".strip()
    detail = []
    if video and audio:
        detail.append(f"{video} with {audio}")
    elif video:
        detail.append(f"{video}, no sound")
    elif audio:
        detail.append(audio)
    if video:
        rate = fmt.get("tbr")
        if rate:
            detail.append(f"{float(rate) / 1000:.1f} Mbps")
    else:
        rate = fmt.get("abr") or fmt.get("tbr")
        if rate:
            detail.append(f"{int(round(float(rate)))} kbps")
    size = (format_size(fmt.get("filesize"))
            or format_size(fmt.get("filesize_approx"), approximate=True))
    if size:
        detail.append(size)
    return {
        "format_id": str(fmt.get("format_id")),
        "short": head,
        "label": ", ".join([head, *detail]),
        "height": int(height) if height else 0,
        "has_video": bool(video),
        "has_audio": bool(audio),
    }


def inspect_media(url, cookies_from_browser=None, cookies_file=None):
    """The site's own metadata for one URL, downloading nothing.

    The stream chooser lists what this returns, and the audio description
    search reads the track labels off it; both want the same call, so it
    is made once and here rather than twice.
    """
    opts = {
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
    }

    def run(opts_dict):
        with yt_dlp.YoutubeDL(opts_dict) as ydl:
            return ydl.extract_info(url, download=False)

    info = _with_cookie_fallback(
        cookies_from_browser, cookies_file,
        make_opts=lambda cookie_opts: {**opts, **cookie_opts},
        run=run,
    )
    if not info:
        raise RuntimeError(f"Could not read any details from: {url}")
    entries = info.get("entries")
    if entries is not None:
        info = next((entry for entry in entries if entry), None)
    if not info:
        raise RuntimeError("That link held nothing to download.")
    return info


def list_formats(url, cookies_from_browser=None, cookies_file=None):
    """Every stream *url* offers, best first, downloading nothing.

    yt-dlp's own order runs worst to best, which is the wrong way round for
    a list someone reads down and stops at: the best stream is the one
    wanted most often, so that is the one offered first.
    """
    info = inspect_media(url, cookies_from_browser, cookies_file)
    seen = set()
    choices = []
    for fmt in reversed(info.get("formats") or []):
        format_id = str(fmt.get("format_id") or "")
        # A storyboard ("mhtml") is a contact sheet rather than something to
        # watch, and a site often lists the same stream more than once.
        if not format_id or format_id in seen or fmt.get("ext") == "mhtml":
            continue
        seen.add(format_id)
        choices.append(format_choice(fmt))
    if not choices:
        raise RuntimeError("That site did not list any streams to choose from.")
    return str(info.get("title") or url), choices


def _save_transcript(url, media_path, cookies_from_browser=None,
                     cookies_file=None):
    """Fetch a URL's captions and write them as text beside its download.

    A separate, subtitles-only pass rather than an option on the download
    itself: a captions request can be refused -- a burst of them earns
    YouTube's "too many requests" -- and that must never cost a download
    that has already finished. This runs once the media is safely on disk,
    and anything that goes wrong here is its own. Returns the transcript's
    path, or "" when the site had no English captions to read.
    """
    out_dir = os.path.dirname(os.path.abspath(media_path))
    opts = {
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        # English, and named one by one rather than patterned: "en.*" also
        # matches every auto-translated variant a site offers (en-de, en-fr
        # and dozens more), which is enough requests to earn a refusal
        # instead of a transcript.
        "subtitleslangs": ["en", "en-US", "en-GB", "en-orig"],
        # vtt and srt carry the words and when they were said; the other
        # formats a site may offer belong to a player and are not read here.
        "subtitlesformat": "vtt/srt/best",
        # The same template the download uses, so the captions land beside
        # the media under the same name and are found from it.
        "outtmpl": os.path.join(out_dir, "%(title).150B [%(id)s].%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "windowsfilenames": True,
    }

    def run(opts_dict):
        with yt_dlp.YoutubeDL(opts_dict) as ydl:
            ydl.download([url])

    _with_cookie_fallback(
        cookies_from_browser, cookies_file,
        make_opts=lambda cookie_opts: {**opts, **cookie_opts},
        run=run,
    )
    return transcript.write_transcript(media_path)


def download(url, out_dir, audio_only=True, audio_format="mp3",
             video_format="mp4", progress_cb=None, cancel_event=None,
             http_headers=None, cookies_from_browser=None,
             cookies_file=None, fix_stream=None, sponsorblock=(),
             embed_metadata=False, max_height=0, save_transcript=False,
             format_id=""):
    """Download one URL. progress_cb receives yt-dlp progress dicts.

    audio_format and video_format both accept "original", which means the
    file is kept in whatever container the site serves: no ffmpeg pass, so
    nothing is re-encoded and the download finishes as soon as the bytes do.

    ``sponsorblock`` lists SponsorBlock categories to cut out, and
    ``embed_metadata`` writes title, chapters and cover art into the file.
    ``max_height`` caps video resolution; 0 takes the best there is.
    ``save_transcript`` saves the site's English captions beside the
    finished file as a readable text transcript -- a second pass, made
    only once the media itself is safely on disk. ``format_id`` downloads
    one stream exactly as the site serves it, whatever the format settings
    say; see list_formats for what can be chosen.
    """
    os.makedirs(out_dir, exist_ok=True)
    completed_paths = []

    def hook(d):
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled()
        if progress_cb is not None:
            progress_cb(d)
        if d.get("status") == "finished" and d.get("filename"):
            completed_paths.append(str(d["filename"]))

    def postprocessor_hook(d):
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled()
        if d.get("status") != "finished":
            return
        info = d.get("info_dict") or {}
        path = d.get("filepath") or info.get("filepath") or info.get("filename")
        if path:
            completed_paths.append(str(path))

    opts = {
        "outtmpl": os.path.join(out_dir, "%(title).150B [%(id)s].%(ext)s"),
        "progress_hooks": [hook],
        "postprocessor_hooks": [postprocessor_hook],
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "continuedl": True,
        "windowsfilenames": True,
        "noprogress": True,
    }
    if http_headers:
        opts["http_headers"] = dict(http_headers)
    final_ext = None
    if format_id:
        # An exact stream is taken exactly as it comes: no container is
        # imposed and nothing is re-encoded, because a stream someone chose
        # out of a list by hand is the one they want, not the one a preset
        # would have picked for them instead.
        opts["format"] = str(format_id)
    elif audio_only:
        opts["format"] = "bestaudio/best"
        if audio_format and audio_format != ORIGINAL_FORMAT:
            final_ext = audio_format
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": audio_format,
                "preferredquality": AUDIO_QUALITY,
            }]
            extra = AUDIO_EXTRA_ARGS.get(audio_format)
            if extra:
                opts["postprocessor_args"] = {"extractaudio": list(extra)}
    else:
        # Always the best streams the site has, whatever they are encoded in;
        # the container is settled afterwards so nothing is thrown away to
        # satisfy it.
        opts["format"] = video_format_selector(max_height)
        if video_format in ("mp4", "mkv"):
            final_ext = video_format
            # A remux, not a re-encode: the picture and sound are the site's
            # own, moved into the container the user asked for.
            opts["merge_output_format"] = video_format
        elif video_format == "avi":
            # AVI cannot hold the codecs modern sites stream, so this one is
            # a real conversion. yt-dlp supplies the Xvid settings itself.
            opts["postprocessors"] = [{
                "key": "FFmpegVideoConvertor",
                "preferedformat": "avi",
            }]
        elif video_format == "x265":
            # Merging into Matroska first guarantees the convertor has
            # something to convert -- MP4 merges can silently fall back to
            # mkv, and yt-dlp skips a conversion that is already in target
            # format. Audio is copied, so only the picture is re-encoded.
            opts["merge_output_format"] = "mkv"
            final_ext = "mp4"
            opts["postprocessors"] = [{
                "key": "FFmpegVideoConvertor",
                "preferedformat": "mp4",
            }]
            opts["postprocessor_args"] = {"videoconvertor": list(X265_ARGS)}
        # "original" (and anything unrecognized) leaves the container to
        # yt-dlp, which keeps the streams as they came.
    added = extra_postprocessors(final_ext, sponsorblock, embed_metadata)
    if added:
        opts["postprocessors"] = list(opts.get("postprocessors", [])) + added
        if any(pp["key"] == "EmbedThumbnail" for pp in added):
            opts["writethumbnail"] = True
    def run(opts_dict):
        with yt_dlp.YoutubeDL(opts_dict) as ydl:
            if fix_stream is None:
                ydl.download([url])
            else:
                # Extract once, let the caller replace short-lived CDN URLs
                # (signed keys that the page served already expired, or a
                # playlist URL yt-dlp would otherwise save as text), then
                # download the fixed result in the same pass. A fix that
                # returns a URL replaces the target entirely; one that
                # returns None has rewritten the extracted formats in place.
                info = ydl.extract_info(url, download=False)
                if not info:
                    raise RuntimeError(
                        f"Could not extract any information from: {url}"
                    )
                replacement = fix_stream(info)
                if replacement:
                    ydl.download([replacement])
                else:
                    ydl.process_ie_result(info, download=True)

    try:
        _with_cookie_fallback(
            cookies_from_browser, cookies_file,
            make_opts=lambda cookie_opts: {**opts, **cookie_opts},
            run=run,
        )
    except Exception:
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled()
        raise
    if cancel_event is not None and cancel_event.is_set():
        raise DownloadCancelled()
    final_path = next(
        (path for path in reversed(completed_paths) if os.path.isfile(path)),
        "",
    )
    if save_transcript and final_path:
        try:
            _save_transcript(
                url, final_path,
                cookies_from_browser=cookies_from_browser,
                cookies_file=cookies_file,
            )
        except Exception:  # noqa: BLE001 - a transcript never fails a download
            pass
    return final_path

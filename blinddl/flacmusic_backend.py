# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Free lossless audio through flac.music.hi.cn.

The site searches public Kuwo metadata and returns a short-lived signed URL
for the audio. No account or sign-in is needed. A track is chosen by title,
artist and length so a cover, live version or remix is not saved by mistake.
This is a third-party service: any failure raises so the caller can use its
YouTube fallback.
"""

import os
import re
import time
import unicodedata

import requests

from . import ytdlp_backend

BASE_URL = "https://flac.music.hi.cn"
PLATFORM = "kuwo"
HTTP_TIMEOUT_S = 20
SEARCH_BUDGET_S = 30.0
DOWNLOAD_BUDGET_S = 180.0
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/137.0.0.0 Safari/537.36"),
    "Referer": BASE_URL + "/",
    "Origin": BASE_URL,
}
_VERSION_WORDS = (
    "live", "cover", "karaoke", "instrumental", "remix", "acoustic",
    "伴奏", "翻唱", "现场", "纯音乐", "钢琴版",
)


class FlacMusicError(RuntimeError):
    """The free FlacMusic source could not supply the track."""


def _normalise(text):
    text = unicodedata.normalize("NFKD", str(text or "").casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("&", " ")
    return " ".join(re.findall(r"[^\W_]+", text, flags=re.UNICODE))


_BRACKETS = re.compile(r"[\(\[（【][^\)\]）】]*[\)\]）】]|《[^》]*》")


def _title_core(text):
    text = str(text or "")
    previous = None
    while previous != text:
        previous = text
        text = _BRACKETS.sub(" ", text)
    return _normalise(text)


def _has_version_word(text, word):
    if word.isascii():
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])",
                              text))
    return word in text


def _is_wrong_version(candidate_title, expected_title):
    candidate = str(candidate_title or "").casefold()
    expected = str(expected_title or "").casefold()
    return any(
        not _has_version_word(expected, word)
        and _has_version_word(candidate, word)
        for word in _VERSION_WORDS
    )


def _title_rank(expected, candidate):
    exp = _title_core(expected)
    cand = _title_core(candidate)
    if not exp or not cand:
        return None
    if exp == cand:
        return 0
    if cand.startswith(exp + " ") or exp.startswith(cand + " "):
        return 1
    if exp in cand or cand in exp:
        return 2
    exp_tokens = set(exp.split())
    cand_tokens = set(cand.split())
    shared = len(exp_tokens & cand_tokens)
    overlap = shared / max(len(exp_tokens), len(cand_tokens), 1)
    return 3 if overlap >= 0.6 else None


def _artist_rank(expected, candidate):
    exp = _normalise(expected)
    cand = _normalise(candidate)
    if not exp or not cand:
        return 2
    if exp == cand:
        return 0
    exp_tokens = set(exp.split())
    cand_tokens = set(cand.split())
    if exp_tokens and exp_tokens <= cand_tokens:
        return 1
    shared = len(exp_tokens & cand_tokens)
    if exp_tokens and shared / len(exp_tokens) >= 0.5:
        return 2
    return None


def _seconds(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _formats(item):
    formats = []
    for entry in item.get("minfo") or []:
        name = str(entry.get("format") or "").strip().lower()
        try:
            bitrate = int(entry.get("bitrate") or 0)
        except (TypeError, ValueError):
            bitrate = 0
        if name and bitrate > 0:
            formats.append({"format": name, "bitrate": bitrate})
    return formats


def _best_format(item):
    formats = _formats(item)
    flac = [fmt for fmt in formats if fmt["format"] == "flac"]
    if flac:
        return max(flac, key=lambda fmt: fmt["bitrate"])
    mp3 = sorted((fmt for fmt in formats if fmt["format"] == "mp3"),
                 key=lambda fmt: fmt["bitrate"], reverse=True)
    return mp3[0] if mp3 else None


def search_tracks(query, limit=10, timeout=HTTP_TIMEOUT_S):
    """Search Kuwo tracks through FlacMusic."""
    response = requests.post(
        f"{BASE_URL}/ajax.php?act=search",
        data={
            "platform": PLATFORM,
            "keyword": query,
            "page": "1",
            "size": str(max(1, min(int(limit), 50))),
        },
        headers=HEADERS,
        timeout=timeout,
    )
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise FlacMusicError("FlacMusic returned an invalid answer.") from exc
    if payload.get("code") != 0:
        raise FlacMusicError(
            payload.get("msg") or "FlacMusic could not search that track.")
    return ((payload.get("data") or {}).get("list") or [])


def _search_queries(attrs):
    title = str(attrs.get("name") or "").strip()
    artist = str(attrs.get("artistName") or "").strip()
    album = str(attrs.get("albumName") or "").strip()
    core = _title_core(title)
    queries = []
    for query in (
        f"{title} {artist}",
        f"{core} {artist}",
        f"{artist} {title}",
        f"{title} {artist} {album}",
        title,
        core,
    ):
        query = " ".join(query.split())
        if query and query not in queries:
            queries.append(query)
    return queries


def rank_candidates(items, attrs):
    """FlacMusic tracks close to *attrs*, the best recording first."""
    expected_title = attrs.get("name")
    expected_artist = attrs.get("artistName")
    expected_s = _seconds(attrs.get("durationInMillis")) / 1000.0
    tolerance = max(8.0, expected_s * 0.05) if expected_s > 0 else 0.0
    ranked = []
    for item in items or []:
        if _is_wrong_version(item.get("name"), expected_title):
            continue
        title_rank = _title_rank(expected_title, item.get("name"))
        if title_rank is None:
            continue
        artist_rank = _artist_rank(expected_artist, item.get("artist"))
        if artist_rank is None:
            continue
        fmt = _best_format(item)
        if fmt is None:
            continue
        candidate_s = _seconds(item.get("duration"))
        if expected_s > 0 and candidate_s > 0:
            if abs(expected_s - candidate_s) > tolerance:
                continue
            delta = abs(expected_s - candidate_s)
        else:
            delta = 0.0
        score = (
            artist_rank,
            title_rank,
            delta,
            0 if fmt["format"] == "flac" else 1,
            -fmt["bitrate"],
        )
        ranked.append((score, item, fmt))
    ranked.sort(key=lambda row: row[0])
    return [(item, fmt) for _score, item, fmt in ranked]


def find_match(attrs):
    """The best (FlacMusic item, format) for an Apple Music track."""
    errors = []
    deadline = time.monotonic() + SEARCH_BUDGET_S
    for query in _search_queries(attrs):
        remaining = deadline - time.monotonic()
        if remaining <= 0.5:
            break
        try:
            items = search_tracks(
                query, timeout=min(HTTP_TIMEOUT_S, remaining))
        except Exception as exc:  # noqa: BLE001 - try the next phrase
            errors.append(str(exc))
            continue
        ranked = rank_candidates(items, attrs)
        if ranked:
            return ranked[0]
        if items:
            errors.append(f"no matching recording for {query}")
    raise FlacMusicError(errors[-1] if errors else "no result")


def _audio_url(item, fmt):
    response = requests.post(
        f"{BASE_URL}/ajax.php?act=getUrl",
        data={
            "platform": PLATFORM,
            "songid": str(item.get("id") or item.get("rid") or ""),
            "format": fmt["format"],
            "bitrate": str(fmt["bitrate"]),
            "time": str(item.get("time") or ""),
            "sign": str(item.get("sign") or ""),
        },
        headers=HEADERS,
        timeout=HTTP_TIMEOUT_S,
    )
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise FlacMusicError("FlacMusic returned an invalid answer.") from exc
    if payload.get("code") != 0:
        raise FlacMusicError(
            payload.get("msg") or "FlacMusic could not make a download link.")
    url = (payload.get("data") or {}).get("url")
    if not url:
        raise FlacMusicError("FlacMusic returned no audio link.")
    return url


def _download_audio(url, dest, cancel_event, progress_cb=None):
    response = requests.get(url, headers=HEADERS, timeout=HTTP_TIMEOUT_S,
                            stream=True)
    response.raise_for_status()
    try:
        total_bytes = int(response.headers.get("Content-Length") or 0)
    except (AttributeError, TypeError, ValueError):
        total_bytes = 0
    total = 0
    first = b""
    started = time.monotonic()
    try:
        with open(dest, "wb") as handle:
            for chunk in response.iter_content(64 * 1024):
                if cancel_event is not None and cancel_event.is_set():
                    raise ytdlp_backend.DownloadCancelled()
                if time.monotonic() - started > DOWNLOAD_BUDGET_S:
                    raise FlacMusicError("FlacMusic took too long to download.")
                if not chunk:
                    continue
                if not first:
                    first = chunk[:16]
                handle.write(chunk)
                total += len(chunk)
                if progress_cb is not None and total_bytes > 0:
                    progress_cb(min(total, total_bytes), total_bytes)
        if total <= 0:
            raise FlacMusicError("FlacMusic returned an empty file.")
        if first.startswith((b"<", b"{")):
            raise FlacMusicError("FlacMusic returned a web page instead of audio.")
    except BaseException:
        try:
            os.remove(dest)
        except OSError:
            pass
        raise


def download_for_attrs(attrs, temp_dir, cancel_event=None, progress_cb=None):
    """Save the best free FlacMusic recording of *attrs* into *temp_dir*."""
    item, fmt = find_match(attrs)
    errors = []
    for attempt in range(2):
        if cancel_event is not None and cancel_event.is_set():
            raise ytdlp_backend.DownloadCancelled()
        try:
            url = _audio_url(item, fmt)
            ext = "flac" if fmt["format"] == "flac" else "mp3"
            dest = os.path.join(temp_dir, f"flacmusic.{ext}")
            if progress_cb is None:
                _download_audio(url, dest, cancel_event)
            else:
                _download_audio(url, dest, cancel_event, progress_cb)
            return dest
        except ytdlp_backend.DownloadCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - the sign may have expired
            errors.append(str(exc))
            if attempt == 0:
                try:
                    item, fmt = find_match(attrs)
                except Exception:  # noqa: BLE001 - report the first error
                    break
    raise FlacMusicError(errors[-1] if errors else "no result")

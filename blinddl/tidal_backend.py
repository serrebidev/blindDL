# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Lossless FLAC for Deezer results without a Deezer account.

A Deezer row with no ARL configured used to fall straight through to a
YouTube Music match: lossy, and sometimes the wrong recording. This finds
the same recording on TIDAL by its ISRC and fetches TIDAL's own FLAC
through the public Rhythmax HiFi API (the service the Flacora TIDAL
extension and tidal.odskyler.com use), which needs no sign-in here.

Both services are third-party and can vanish or change without notice;
every failure raises, so the caller keeps its YouTube fallback.
"""

import json
import os
import re
import subprocess
import threading
import time
import uuid

import requests

from . import ytdlp_backend

_TIDAL_TOKEN_URL = "https://auth.odskyler.workers.dev/token"
_TIDAL_API = "https://api.tidal.com/v1"
_HIFI_API = "https://hifi.odskyler.com"
_COUNTRY = "US"
# Best first. A track missing the hi-res tier still has CD-quality FLAC.
_QUALITIES = ("HI_RES_LOSSLESS", "LOSSLESS")
HTTP_TIMEOUT_S = 30

_tokens = {}
_token_lock = threading.Lock()


def _token(url):
    """A cached bearer token from *url*, refreshed a minute before expiry."""
    with _token_lock:
        token, expires = _tokens.get(url, (None, 0.0))
        if token and time.monotonic() < expires:
            return token
        response = requests.get(url, timeout=HTTP_TIMEOUT_S)
        response.raise_for_status()
        data = response.json()
        token = data.get("access_token")
        if not token:
            raise RuntimeError("The TIDAL token service returned no token.")
        life = max(60, int(data.get("expires_in") or 3600) - 60)
        _tokens[url] = (token, time.monotonic() + life)
        return token


def _get(base, token_url, path, params):
    response = requests.get(
        f"{base}{path}", params=params, timeout=HTTP_TIMEOUT_S,
        headers={"Authorization": f"Bearer {_token(token_url)}"})
    if response.status_code == 401:
        with _token_lock:
            _tokens.pop(token_url, None)
        response = requests.get(
            f"{base}{path}", params=params, timeout=HTTP_TIMEOUT_S,
            headers={"Authorization": f"Bearer {_token(token_url)}"})
    response.raise_for_status()
    return response.json()


def track_for_isrc(isrc):
    """The TIDAL track (a dict) carrying *isrc*, or None."""
    if not isrc:
        return None
    data = _get(_TIDAL_API, _TIDAL_TOKEN_URL, "/tracks",
                {"isrc": isrc, "countryCode": _COUNTRY})
    tracks = [track for track in data.get("items") or ()
              if track.get("streamReady") and track.get("allowStreaming")]
    return tracks[0] if tracks else None


def manifest_url(track_id, qualities=_QUALITIES):
    """A DASH manifest URL for the whole FLAC recording of *track_id*.

    The hi-res manifest is adaptive: AAC and FLAC renditions side by side.
    The LOSSLESS one carries CD FLAC alone.
    """
    last_error = None
    for quality in qualities:
        try:
            data = _get(_HIFI_API, f"{_HIFI_API}/token", "/manifests",
                        {"id": track_id, "quality": quality})
        except requests.RequestException as exc:
            last_error = exc
            continue
        attributes = ((data.get("data") or {}).get("attributes")) or {}
        # PREVIEW means TIDAL handed back a 30-second clip; never save that
        # as the track.
        if attributes.get("uri") and attributes.get(
                "trackPresentation") == "FULL":
            return attributes["uri"]
    raise RuntimeError(
        f"TIDAL had no full lossless stream for track {track_id}."
        + (f" ({last_error})" if last_error else ""))


def deezer_track(track_id):
    """Public Deezer metadata for one track (no ARL needed)."""
    response = requests.get(f"https://api.deezer.com/track/{track_id}",
                            timeout=HTTP_TIMEOUT_S)
    response.raise_for_status()
    data = response.json()
    if data.get("error"):
        raise RuntimeError(f"Deezer has no track {track_id}.")
    return data


def stream_for_deezer(track_id):
    """A playable FLAC manifest URL for one Deezer track, via its ISRC."""
    track = track_for_isrc(deezer_track(track_id).get("isrc"))
    if track is None:
        raise RuntimeError("This recording is not on TIDAL.")
    # FLAC alone: an adaptive player could otherwise settle on the AAC.
    return manifest_url(track["id"], qualities=("LOSSLESS",))


def _best_flac_stream(source):
    """Index of the highest-resolution FLAC rendition in *source*."""
    try:
        completed = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=index,codec_name,sample_rate,bits_per_raw_sample",
             "-of", "json", source],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        raise RuntimeError("ffprobe was not found.") from None
    streams = [
        stream for stream in json.loads(completed.stdout or "{}").get(
            "streams", ())
        if stream.get("codec_name") == "flac"
    ]
    if not streams:
        raise RuntimeError("TIDAL's manifest has no FLAC rendition.")

    def resolution(stream):
        def number(key):
            value = str(stream.get(key) or "0")
            return int(value) if value.isdigit() else 0
        return number("bits_per_raw_sample"), number("sample_rate")

    return max(streams, key=resolution)["index"]


def _gw_meta(data):
    """Deezer public-API fields under the gateway names the taggers read."""
    album = data.get("album") or {}
    artist = data.get("artist") or {}
    return {
        "SNG_TITLE": data.get("title") or "",
        "ART_NAME": artist.get("name") or "",
        "ALB_TITLE": album.get("title") or "",
        "PHYSICAL_RELEASE_DATE": data.get("release_date") or "",
        "TRACK_NUMBER": data.get("track_position") or "",
        "DISK_NUMBER": data.get("disk_number") or "",
        "ISRC": data.get("isrc") or "",
        "DURATION": data.get("duration") or 0,
        "ALB_PICTURE": album.get("md5_image") or "",
    }


def _ffmpeg_copy(source, dest, duration_s, progress_cb, cancel_event):
    """Copy the FLAC out of a DASH manifest, reporting time as progress."""
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
               "-y", "-i", source, "-map", f"0:{_best_flac_stream(source)}",
               "-c:a", "copy",
               "-f", "flac", "-progress", "pipe:1", "-nostats", dest]
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE,
            # One pipe for both: ffmpeg stops dead once a second one that
            # nobody is reading has filled up with warnings.
            stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        raise RuntimeError("ffmpeg was not found.") from None
    total_us = max(1, int(duration_s or 0)) * 1_000_000
    error = ""
    for line in process.stdout:
        if cancel_event is not None and cancel_event.is_set():
            process.kill()
            process.wait()
            raise ytdlp_backend.DownloadCancelled()
        key, _sep, value = line.strip().partition("=")
        if key == "out_time_us" and value.isdigit() and progress_cb:
            progress_cb(min(int(value), total_us), total_us)
        elif not re.fullmatch(r"\w+=\s*\S*\s*", line):
            error = (error + line)[-300:]
    if process.wait() != 0:
        raise RuntimeError(f"ffmpeg could not save the TIDAL FLAC: "
                           f"{error.strip()[-300:]}")


def download_deezer(url, out_dir, config, progress_cb=None,
                    cancel_event=None):
    """Save one Deezer track URL as TIDAL's FLAC, tagged with Deezer's data.

    Same file layout and tags as an ARL download. Raises on any failure so
    the caller can fall back to YouTube.
    """
    from . import deezer_backend

    track_id = deezer_backend._track_id(url)
    data = deezer_track(track_id)
    track = track_for_isrc(data.get("isrc"))
    if track is None:
        raise RuntimeError("This recording is not on TIDAL.")
    source = manifest_url(track["id"])
    meta = _gw_meta(data)

    artist = deezer_backend._sanitize(meta["ART_NAME"] or "Unknown artist")
    title = deezer_backend._sanitize(meta["SNG_TITLE"] or str(track_id))
    number = str(meta["TRACK_NUMBER"]).strip()
    prefix = f"{int(number):02d} - " if number.isdecimal() else ""
    dest = deezer_backend._own_path(
        os.path.join(out_dir, artist, f"{prefix}{artist} - {title}.flac"),
        str(meta.get("ALB_TITLE") or ""))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    # Same staging rule as Deezer: a half-written file never sits at the
    # final path.
    partial = f"{dest}.{uuid.uuid4().hex}.part"
    try:
        _ffmpeg_copy(source, partial, track.get("duration") or meta["DURATION"],
                     progress_cb, cancel_event)
        os.replace(partial, dest)
    except BaseException:
        try:
            os.remove(partial)
        except OSError:
            pass
        raise

    try:
        cover = deezer_backend._cover_bytes(meta["ALB_PICTURE"])
        lyrics = (deezer_backend._fetch_lrclib_lyrics(meta)
                  if config.get("sideb_lyrics") else None)
        deezer_backend._tag_flac(dest, meta, cover, lyrics)
    except Exception:  # noqa: BLE001 - tags are not worth losing audio
        pass
    return dest

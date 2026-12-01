# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Resolve a YouTube video to its audio stream in one request, without yt-dlp.

yt-dlp asks as the YouTube website does, so every link comes back scrambled
and is unscrambled by running YouTube's player JavaScript: about three
seconds before a preview can start. YouTube's own apps are answered with
plain, playable links instead. This asks as the Vision Pro app, then the
iPhone app, then the Android VR app, the way lib_YTPYP (the core of the
foo_ytpyp foobar2000 component, MIT) does, and answers in a fraction of a
second.

It only ever speeds up playback. Anything it cannot answer -- a private,
age-gated or region-locked video, or YouTube changing these clients --
returns None, and the caller resolves through yt-dlp as before.
"""

import random
import re
import string
import threading
import time
from urllib.parse import parse_qs, urlparse

import requests

_TIMEOUT_S = 10
_VISIONOS_UA = ("com.google.visionos.youtube/1.02(RealityDevice14,1; U; "
                "CPU visionOS 25_6_0 like Mac OS X; GB)")
_VISIONOS = {
    "clientName": "VISIONOS", "clientVersion": "1.02",
    "clientScreen": "WATCH", "platform": "MOBILE",
    "deviceMake": "Apple", "deviceModel": "RealityDevice14,1",
    "osName": "visionOS", "osVersion": "25.6.0.23O471",
    "hl": "en-GB", "gl": "GB", "utcOffsetMinutes": 0,
}
_IOS_UA = ("com.google.ios.youtube/21.03.2 (iPhone16,2; U; CPU iOS 18_7_2 "
           "like Mac OS X; en_US)")
_IOS = {
    "clientName": "IOS", "clientVersion": "21.03.2",
    "deviceMake": "Apple", "deviceModel": "iPhone16,2",
    "osName": "iOS", "osVersion": "18.7.2.22H124", "hl": "en", "gl": "US",
}
_ANDROID_VR = {"clientName": "ANDROID_VR", "clientVersion": "1.56.21",
               "hl": "en", "gl": "US"}
_PLAYER = "https://youtubei.googleapis.com/youtubei/v1/player?prettyPrint=false"
_ANDROID_VR_PLAYER = ("https://www.youtube.com/youtubei/v1/player?"
                      "key=AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8")
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")

_visitor = {"data": "", "at": 0.0}
_visitor_lock = threading.Lock()


def video_id(url):
    """The 11-character id of a single YouTube video link, or None."""
    text = str(url or "").strip()
    if _VIDEO_ID.match(text):
        return text
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in _HOSTS):
        return None
    if host.endswith("youtu.be"):
        candidate = parsed.path.strip("/").split("/")[0]
    else:
        candidate = (parse_qs(parsed.query).get("v") or [""])[0]
        if not candidate:
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 2 and parts[0] in ("shorts", "live", "embed", "v"):
                candidate = parts[1]
    return candidate if _VIDEO_ID.match(candidate or "") else None


def _nonce(length):
    alphabet = string.ascii_letters + string.digits + "-_"
    return "".join(random.choice(alphabet) for _ in range(length))


def _visitor_data():
    """An anonymous visitor session, as a fresh app install gets; kept a day."""
    with _visitor_lock:
        if _visitor["data"] and time.monotonic() - _visitor["at"] < 86400:
            return _visitor["data"]
    response = requests.post(
        "https://www.youtube.com/youtubei/v1/visitor_id?prettyPrint=false",
        json={"context": {"client": _VISIONOS}},
        headers={"User-Agent": _VISIONOS_UA}, timeout=_TIMEOUT_S)
    response.raise_for_status()
    data = response.json()["responseContext"]["visitorData"]
    with _visitor_lock:
        _visitor.update(data=data, at=time.monotonic())
    return data


def _rank(fmt):
    """Original language over AI dubs, normal dynamics over DRC, bitrate."""
    track = fmt.get("audioTrack")
    original = (not isinstance(track, dict) or bool(track.get("audioIsDefault"))
                or "original" in str(track.get("displayName") or "").lower())
    return original, not fmt.get("isDrc"), int(fmt.get("bitrate") or 0)


def _ask(vid, client):
    cpn = _nonce(16)
    if client == "VISIONOS":
        context = dict(_VISIONOS)
        try:
            context["visitorData"] = _visitor_data()
        except Exception:  # noqa: BLE001 - the request is still worth making
            pass
        url = f"{_PLAYER}&t={_nonce(12)}&id={vid}"
        agent = _VISIONOS_UA
        body = {"context": {"client": context,
                            "request": {"internalExperimentFlags": [],
                                        "useSsl": True},
                            "user": {"lockedSafetyMode": False}}}
    elif client == "IOS":
        url, agent = _PLAYER, _IOS_UA
        body = {"context": {"client": _IOS}}
    else:
        url, agent, cpn = (_ANDROID_VR_PLAYER,
                           "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "")
        body = {"context": {"client": _ANDROID_VR}}
    body.update(videoId=vid, contentCheckOk=True, racyCheckOk=True)
    if cpn:
        body["cpn"] = cpn
    response = requests.post(url, json=body, timeout=_TIMEOUT_S, headers={
        "User-Agent": agent, "X-Goog-Api-Format-Version": "2"})
    response.raise_for_status()
    data = response.json()
    if (data.get("playabilityStatus") or {}).get("status") != "OK":
        return None
    if (data.get("videoDetails") or {}).get("videoId") not in (None, vid):
        return None
    formats = [
        fmt for fmt in (data.get("streamingData") or {}).get(
            "adaptiveFormats") or ()
        if str(fmt.get("mimeType") or "").startswith("audio/") and fmt.get("url")
    ]
    if not formats:
        return None
    stream = max(formats, key=_rank)["url"]
    # The playback nonce: without it googlevideo throttles or cuts the
    # stream off partway through for these two clients.
    return f"{stream}&cpn={cpn}" if cpn and "cpn=" not in stream else stream


def audio_url(url):
    """A directly playable audio stream URL for one YouTube video, or None."""
    vid = video_id(url)
    if vid is None:
        return None
    for client in ("VISIONOS", "IOS", "ANDROID_VR"):
        try:
            stream = _ask(vid, client)
        except Exception:  # noqa: BLE001 - try the next client, then yt-dlp
            continue
        if stream:
            return stream
    return None

# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Apple Music backend: search, resolve, and download in-process.

Searching uses the iTunes Search API, which is public, credential-free, and
serves the same catalogue Apple Music's own pages use. Downloading runs the
Apple Music web pipeline entirely inside blindDL -- anonymous developer
token, catalog metadata, Widevine L3 license exchange, then a CENC
decrypt-and-remux to M4A (yt-dlp's HLS downloader assembles the encrypted
fragmented MP4 and ffmpeg's MOV demuxer decrypts it) -- the same technique
the gamdl / AppleMusicDecrypt family of tools pioneered. When gamdl 3.9.1+
or 5.x is installed separately, blindDL prefers it for M4A downloads and
keeps its dependency environment isolated from blindDL. Without gamdl, the
built-in yt-dlp/ffmpeg path remains available.

A full track from Apple's own stream still needs an Apple Music subscription.
Export your browser cookies while logged in at music.apple.com (Settings,
Accounts, Apple Music, Copy from browser) and point the cookies file setting
at the export. With no cookies file set, downloads use a free fallback: the
same catalogue metadata identifies the track by ISRC, TIDAL supplies its
lossless recording, FlacMusic supplies a free lossless recording when TIDAL
does not have it, and a YouTube Music match is used when both fail. The
selected output format is applied to that recording.
"""

import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from urllib.parse import parse_qs, urlparse

import requests

from . import flacmusic_backend, search_kind, tidal_backend, ytdlp_backend
from .search_kind import (
    ARTIST_SCOPE_ALBUMS,
    ARTIST_SCOPE_ALL,
    ARTIST_SCOPE_PLAYLISTS,
    KIND_ALBUM,
    KIND_ARTIST,
    KIND_BEST,
    KIND_PLAYLIST,
    KIND_TRACK,
)

_SEARCH_SOURCE = "Apple Music"
_ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
_ITUNES_LOOKUP_URL = "https://itunes.apple.com/lookup"
_AMP_API_URL = "https://amp-api.music.apple.com"
_LOG = logging.getLogger(__name__)

# Output formats for Apple Music downloads. ``m4a`` keeps Apple's AAC
# untouched; the MP3 options re-encode it through libmp3lame (present in the
# ffmpeg blindDL ships). V0 and V2 are LAME's VBR quality settings (V0 is
# roughly the same bitrate as the original 256 kbps AAC), and 320k is a
# constant bitrate.
APPLE_OUTPUT_FORMATS = {
    "m4a": {"label": "M4A (AAC, original)", "ext": "m4a",
            "ffmpeg_args": []},
    "alac": {"label": "ALAC (lossless, .m4a)", "ext": "m4a",
             "ffmpeg_args": []},
    "mp3_v0": {"label": "MP3 V0 (~245 kbps VBR)", "ext": "mp3",
                "ffmpeg_args": ["-q:a", "0"]},
    "mp3_v2": {"label": "MP3 V2 (~190 kbps VBR)", "ext": "mp3",
                "ffmpeg_args": ["-q:a", "2"]},
    "mp3_320": {"label": "MP3 320 kbps (CBR)", "ext": "mp3",
                 "ffmpeg_args": ["-b:a", "320k"]},
}

# music.apple.com / geo.music.apple.com / embed.music.apple.com media
# links: /{cc}/{type}/... where type is a known media type, so a bare
# music.apple.com page never gets routed to this backend.
_APPLE_URL_RE = re.compile(
    r"^https?://(?:[a-z0-9-]+\.)?music\.apple\.com/(?:[a-z]{2}/)?"
    r"(?:library/)?"
    r"(?:songs?|albums?|playlists?|artists?|music-videos?|posts?|stations?"
    r"|library-songs?|library-albums?|library-playlists?)/",
    re.IGNORECASE)
# Legacy iTunes storefront links: itunes.apple.com/us/album/{slug}/id123
_ITUNES_STORE_URL_RE = re.compile(
    r"^https?://itunes\.apple\.com/[^/]+/(?:song|album|playlist|artist)/",
    re.IGNORECASE)
_ITUNES_ID_PART_RE = re.compile(r"^id(\d+)$", re.IGNORECASE)

_MEDIA_TYPE_MAP = {
    "song": "song", "songs": "song",
    "album": "album", "albums": "album",
    "playlist": "playlist", "playlists": "playlist",
    "artist": "artist", "artists": "artist",
    "music-video": "music_video", "music-videos": "music_video",
    "musicvideo": "music_video",
    "post": "post", "station": "station", "stations": "station",
    "library-song": "song", "library-songs": "song",
    "library-album": "album", "library-albums": "album",
    "library-playlist": "playlist", "library-playlists": "playlist",
}

_UNSUPPORTED_MEDIA_TYPES = ("artist", "music_video", "post", "station")


def _normalise_storefront(value, default="us"):
    value = str(value or "").strip().lower()
    return value if re.fullmatch(r"[a-z]{2}", value) else default


def _config_storefront(config):
    return _normalise_storefront((config or {}).get("apple_music_storefront"), "us")


def _url_has_explicit_storefront(url):
    parsed = urlparse(str(url or "").strip())
    host = (parsed.hostname or "").lower()
    parts = [p for p in (parsed.path or "").strip("/").split("/") if p]
    if host == "itunes.apple.com":
        return (len(parts) >= 3
                and bool(re.fullmatch(r"[a-z]{2}", parts[0], re.IGNORECASE)))
    if parts and re.fullmatch(r"[a-z]{2}", parts[0], re.IGNORECASE):
        rest = parts[1].lower() if len(parts) > 1 else ""
        return rest in _MEDIA_TYPE_MAP or rest == "library"
    return False


def _storefront_for(info, config=None):
    """Storefront for a parsed link, honouring the configured default."""
    storefront = info.get("storefront") or "us"
    configured = str((config or {}).get("apple_music_storefront") or "").strip()
    if configured and not _url_has_explicit_storefront(info.get("url")):
        storefront = _config_storefront(config)
    return _normalise_storefront(storefront)


def _amp_artwork_url(artwork, size=600):
    template = str((artwork or {}).get("url") or "")
    if not template:
        return ""
    return (template.replace("{w}", str(size)).replace("{h}", str(size))
            .replace("{f}", "jpg").replace("{c}", "bb"))


def is_apple_music_url(url):
    """True for any URL blindDL can hand to the Apple Music backend."""
    url = str(url or "")
    return bool(_APPLE_URL_RE.search(url) or _ITUNES_STORE_URL_RE.search(url))


def parse_apple_url(url):
    """Split an Apple Music link into its parts.

    Returns a dict with ``storefront``, ``media_type`` (song/album/playlist/
    ...), ``media_id`` and an optional ``sub_id`` (the ``?i=`` song id on an
    album page), or None when the URL is not a supported Apple Music link.
    """
    url = str(url or "").strip()
    if not url:
        return None
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not (host == "music.apple.com"
            or host.endswith(".music.apple.com")
            or host == "itunes.apple.com"):
        return None
    query = parse_qs(parsed.query)
    sub_id = (query.get("i") or [None])[0]
    if sub_id and not re.fullmatch(r"\d+|[a-z]{1,2}\.[A-Za-z0-9._-]+",
                                   str(sub_id), re.IGNORECASE):
        sub_id = None
    path = parsed.path or ""
    media_id = None
    media_type = None
    storefront = None
    is_library = False
    if host == "itunes.apple.com":
        parts = [p for p in path.strip("/").split("/") if p]
        # /{country}/{type}/{slug}/id{id} or /{country}/{type}/id{id}
        if len(parts) >= 3:
            storefront, media_type = parts[0].lower(), parts[1]
            for part in parts[2:]:
                match = _ITUNES_ID_PART_RE.match(part)
                if match:
                    media_id = match.group(1)
                    break
    else:
        # music.apple.com/{cc}/{type}/{slug}/{id}, /{type}/{id}, and
        # music.apple.com/{cc}/library/{type}/{id} all name the same media.
        parts = [p for p in path.strip("/").split("/") if p]
        if (len(parts) >= 2 and re.fullmatch(r"[a-z]{2}", parts[0], re.IGNORECASE)
                and (parts[1].lower() in _MEDIA_TYPE_MAP
                     or parts[1].lower() == "library")):
            storefront = parts[0].lower()
            parts = parts[1:]
        if parts and parts[0].lower() == "library":
            is_library = True
            parts = parts[1:]
        if parts and parts[0].lower().startswith("library-"):
            is_library = True
            media_type = parts[0].lower()[len("library-"):]
            id_parts = parts[1:]
        elif parts:
            media_type = parts[0].lower()
            id_parts = parts[1:]
        else:
            id_parts = []
        for part in reversed(id_parts):
            id_match = _ITUNES_ID_PART_RE.match(part)
            if id_match:
                media_id = id_match.group(1)
                break
            # Catalog ids are numeric (songs, albums, artists) or prefixed
            # (playlists: pl.*, library items: i.*, l.*, p.*).
            if re.fullmatch(r"\d+|[a-z]{1,2}\.[A-Za-z0-9._-]+",
                            part or "", re.IGNORECASE):
                media_id = part
                break
    if not media_id:
        return None
    media_type = _MEDIA_TYPE_MAP.get(str(media_type or "").lower())
    if media_type is None:
        return None
    return {
        "storefront": _normalise_storefront(storefront, "us"),
        "media_type": media_type,
        "media_id": media_id,
        "sub_id": sub_id,
        "url": url,
        "library": is_library,
    }


# What the iTunes Search API is asked to match for each Search tab search
# type: an entity to return, and the one field to match on. Best match sends
# no attribute at all, which is what makes it search everything.
_ITUNES_SEARCH_KINDS = {
    KIND_BEST: ("song", None),
    KIND_TRACK: ("song", "songTerm"),
    KIND_ARTIST: ("song", "artistTerm"),
    KIND_ALBUM: ("album", "albumTerm"),
}


def supports_kind(kind):
    """Every search type reaches a catalogue that can answer it.

    Four of them are one named field of an iTunes search. Playlist is the
    exception: iTunes search has no playlist entity, so it is answered by
    the anonymous catalog API instead -- the same one the Playlists scope
    of an Artist search already used.
    """
    kind = search_kind.normalize(kind)
    return kind in _ITUNES_SEARCH_KINDS or kind == KIND_PLAYLIST


def search(query, config=None, order=None, kind=KIND_BEST,
           artist_scope=ARTIST_SCOPE_ALL):
    """Search Apple Music through iTunes' public, credential-free API.

    The catalogue behind music.apple.com is the one the iTunes Search API
    serves, so a hit's trackViewUrl resolves to the same song there. It
    returns up to 200 tracks, which is what the Search tab lists.

    *kind* is the Search tab's search type. Album and Playlist return one
    row per release, which downloads as every track on it; the others return
    tracks, matched on the whole entry or on just the title or artist.

    An artist search takes *artist_scope* further: songs, albums, playlists,
    or all three. Songs and albums come from the iTunes Search API (which
    can match the artist field); playlists need the catalog API, since
    iTunes search has no playlist entity.
    """
    kind = search_kind.normalize(kind)
    artist_scope = search_kind.normalize_artist_scope(artist_scope)

    storefront = _config_storefront(config)

    def itunes_search(entity, attribute, item_kind):
        params = {
            "term": query,
            "media": "music",
            "entity": entity,
            "limit": 200,
            "country": storefront,
        }
        if attribute:
            params["attribute"] = attribute
        try:
            response = _http_get(_ITUNES_SEARCH_URL, params=params)
            results = response.json().get("results", [])
        except (requests.RequestException, ValueError):
            return []
        items = []
        for entry in results:
            if item_kind == KIND_ALBUM:
                url = entry.get("collectionViewUrl") or ""
                if url:
                    items.append(_album_item(entry, url))
                continue
            url = entry.get("trackViewUrl") or ""
            if not url:
                continue
            items.append(_track_item(entry, url))
        return items

    if kind == KIND_PLAYLIST:
        return _catalog_playlist_search(query, storefront=storefront)

    if kind == KIND_ARTIST:
        if artist_scope == ARTIST_SCOPE_ALBUMS:
            return itunes_search("album", "artistTerm", KIND_ALBUM)
        if artist_scope == ARTIST_SCOPE_PLAYLISTS:
            return _catalog_playlist_search(query, storefront=storefront)
        if artist_scope == ARTIST_SCOPE_ALL:
            # Split the 200-row budget so songs do not crowd out the
            # albums and playlists.
            budget = 200 // 3
            items = itunes_search("song", "artistTerm", KIND_TRACK)[:budget]
            items.extend(itunes_search("album", "artistTerm", KIND_ALBUM)[:budget])
            items.extend(_catalog_playlist_search(query, budget,
                                                  storefront=storefront))
            return items
        # ARTIST_SCOPE_SONGS
        return itunes_search("song", "artistTerm", KIND_TRACK)

    entity, attribute = _ITUNES_SEARCH_KINDS.get(
        kind, _ITUNES_SEARCH_KINDS[KIND_BEST]
    )
    return itunes_search(entity, attribute, kind)


def _catalog_playlist_search(query, limit=25, storefront="us"):
    """Playlists matching *query*, from the anonymous catalog API.

    iTunes' public search has no playlist entity, so a Playlist search --
    and the Playlists scope of an Artist search -- cannot be answered by
    that API. The anonymous catalog client is credential-free, exactly like
    iTunes search, and caps a request at 25 results (larger limits are
    answered with HTTP 400).
    """
    limit = max(1, min(int(limit or 25), 25))
    storefront = _normalise_storefront(storefront)
    try:
        api = _anonymous_api(storefront)
        results = api.getsearchresults(
            query, types="playlists", limit=limit)
    except Exception:  # noqa: BLE001 - offline or token failure
        return []
    data = (results.get("results", {}).get("playlists", {}).get("data")
            or [])
    return [_catalog_playlist_item(playlist, storefront)
            for playlist in data]


def _catalog_playlist_item(playlist, storefront="us"):
    """One row for a whole Apple Music playlist."""
    attrs = playlist.get("attributes") or {}
    name = attrs.get("name") or "Unknown playlist"
    playlist_id = playlist.get("id") or ""
    track_count = int(attrs.get("trackCount") or 0)
    storefront = _normalise_storefront(storefront)
    return {
        "id": f"applemusic:playlist:{playlist_id or name}",
        # Like an album row: pressing Enter resolves it to its tracks
        # before anything reaches the queue.
        "kind": "applemusic_playlist",
        "title": name,
        "artist": attrs.get("curatorName") or "",
        "album": "",
        "source": _SEARCH_SOURCE,
        "duration_s": 0,
        "tracks": track_count,
        "format": search_kind.playlist_type_label(track_count),
        "url": (f"https://music.apple.com/{storefront}/playlist/{playlist_id}"
                if playlist_id else ""),
        "artwork_url": _amp_artwork_url(attrs.get("artwork")),
    }


def _album_item(collection, url):
    """One row for a whole album, which downloads as all of its tracks."""
    tracks = int(collection.get("trackCount") or 0)
    title = collection.get("collectionName") or "Unknown album"
    return {
        "id": f"applemusic:album:{collection.get('collectionId') or url}",
        # Resolved to its tracks by the Search tab before anything is
        # queued; the queue only ever sees ordinary Apple Music items.
        "kind": "applemusic_album",
        "title": title,
        "artist": collection.get("artistName") or "",
        "album": title,
        # The catalogue ids behind those two names, which is what lets the
        # row be opened as its track list or as its artist's releases.
        "album_id": str(collection.get("collectionId") or ""),
        "artist_id": str(collection.get("artistId") or ""),
        "source": _SEARCH_SOURCE,
        "duration_s": 0,
        "tracks": tracks,
        "format": search_kind.album_type_label(tracks),
        "url": url,
        "artwork_url": _larger_artwork(collection.get("artworkUrl100") or ""),
    }


def _track_item(track, url):
    return {
        "id": f"applemusic:{track.get('trackId') or url}",
        "kind": "applemusic",
        "title": track.get("trackName") or "Unknown title",
        "artist": track.get("artistName") or "",
        "album": track.get("collectionName") or "",
        # A search result names an album and an artist; these are the ids
        # that turn those names back into places the Search tab can open.
        # The catalog API's own track records carry neither, so a row from
        # there arrives with "" and simply cannot be browsed from.
        "album_id": str(track.get("collectionId") or ""),
        "artist_id": str(track.get("artistId") or ""),
        "source": _SEARCH_SOURCE,
        "duration_s": int(track.get("trackTimeMillis") or 0) // 1000,
        "url": url,
        "preview_url": track.get("previewUrl") or "",
        "artwork_url": _larger_artwork(track.get("artworkUrl100") or ""),
    }


def _larger_artwork(artwork_url):
    return re.sub(r"\d+x\d+bb", "600x600bb", str(artwork_url or ""))


def _http_get(url, params=None, timeout=30, retries=3):
    """GET with timeout and retries for throttling and temporary errors."""
    last_error = None
    for attempt in range(retries):
        try:
            response = requests.get(url, params=params, timeout=timeout)
            if (getattr(response, "status_code", None)
                    in (429, 500, 502, 503, 504)
                    and attempt < retries - 1):
                retry_after = None
                try:
                    retry_after = float(
                        (getattr(response, "headers", {}) or {}).get(
                            "Retry-After", ""))
                except (TypeError, ValueError):
                    pass
                time.sleep(min(retry_after, 10.0) if retry_after is not None
                           else 0.2 * (attempt + 1))
                continue
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            last_error = exc
            if attempt == retries - 1:
                raise
            time.sleep(0.2 * (attempt + 1))
    raise last_error or RuntimeError(f"Could not fetch {url}")


def _lookup(media_id, entity="song", country="us"):
    """One iTunes lookup call; returns the results list or []."""
    country = _normalise_storefront(country)
    try:
        response = _http_get(
            _ITUNES_LOOKUP_URL,
            params={"id": media_id, "entity": entity, "limit": 200,
                    "country": country},
        )
        results = response.json().get("results", [])
    except (requests.RequestException, ValueError):
        return []
    return results or []


def _lookup_song_item(media_id, url, country="us"):
    """Resolve a single song's metadata through the iTunes lookup API."""
    results = _lookup(media_id, entity="song", country=country)
    track = next(
        (result for result in results
         if str(result.get("trackId")) == str(media_id)),
        results[0] if results else None,
    )
    if not track or not track.get("trackViewUrl"):
        return None
    return _track_item(track, url)


def _collection_items(info, url, config=None):
    """Resolve an album or playlist link to its track list.

    The iTunes lookup API returns the release as its first result and every
    track after it, which is exactly what the URL tab's picker needs. Falls
    back to an empty list when the link cannot be resolved, and the caller
    then returns a single placeholder item.
    """
    storefront = _storefront_for(info, config)
    items, _title = album_items(info["media_id"], storefront)
    return items


# -- browsing the catalogue -------------------------------------------------
#
# A search result names an album and an artist, and those were two strings in
# two columns. These two calls turn them back into places: the album a track
# came off, and everything its artist has released. They are what the Search
# tab's "Show album tracks" and "Show artist's releases" do.


def album_items(album_id, country="us"):
    """(track rows, album title) for one Apple Music album id.

    iTunes' lookup answers an album with the release itself and then one
    entry per track, in the running order of the release. An id it does not
    know -- a playlist's ``pl.*``, most obviously -- comes back with nothing
    to list rather than raising, so the caller can fall back. When iTunes
    reports more tracks than it returned (its 200-row cap), the catalog API
    supplies the complete list.
    """
    album_id = str(album_id or "").strip()
    if not album_id:
        raise RuntimeError("No Apple Music album id on that result.")
    country = _normalise_storefront(country)
    results = _lookup(album_id, entity="song", country=country)
    if len(results) < 2:
        return [], ""
    collection = results[0]
    title = collection.get("collectionName") or ""
    items = []
    for track in results[1:]:
        track_url = track.get("trackViewUrl") or ""
        if not track_url:
            continue
        item = _track_item(track, track_url)
        item["album"] = item["album"] or title
        items.append(item)
    try:
        expected = int(collection.get("trackCount") or 0)
    except (TypeError, ValueError):
        expected = 0
    if len(items) < expected or len(results) >= 200:
        catalog_items, catalog_title = _amp_album_items(album_id, country)
        if len(catalog_items) > len(items):
            return catalog_items, catalog_title or title
    return items, title


def artist_albums(artist_id, country="us"):
    """(album rows, artist name) for one Apple Music artist id.

    The same lookup, asked for albums: the artist comes back first and every
    release iTunes lists for them after it -- albums, EPs and singles alike
    -- so a discography can be walked one release at a time.
    """
    artist_id = str(artist_id or "").strip()
    if not artist_id:
        raise RuntimeError("No Apple Music artist id on that result.")
    results = _lookup(artist_id, entity="album",
                      country=_normalise_storefront(country))
    name = ""
    items = []
    seen = set()
    for entry in results:
        name = name or entry.get("artistName") or ""
        url = entry.get("collectionViewUrl") or ""
        # The first result is the artist record itself, which has a name and
        # no release to open; anything else without a link cannot be opened
        # either.
        if not url or not entry.get("collectionId"):
            continue
        item = _album_item(entry, url)
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        items.append(item)
    return items, name


def _amp_album_items(album_id, country="us"):
    """Full album track list through the catalog API (all pages)."""
    storefront = _normalise_storefront(country)
    try:
        api = _anonymous_api(storefront)
        collection = _catalog_album(
            api, album_id, storefronts=_catalog_storefronts(storefront))
    except Exception:  # noqa: BLE001 - keep the iTunes fallback usable
        return [], ""
    name = _attr(collection, "name")
    items = _collection_to_items(collection, storefront)
    return items, name


def _placeholder_item(url, media_type):
    """A single un-resolved item so the queue can still proceed."""
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    return {
        "id": f"applemusic:{url}",
        "kind": "applemusic",
        "title": slug or f"Apple Music {media_type}",
        "artist": "",
        "source": _SEARCH_SOURCE,
        "duration_s": 0,
        "url": url,
    }


def extract_flat(url, config=None):
    """Resolve an Apple Music URL into queue items with real metadata.

    Songs resolve through the iTunes lookup API. Albums and playlists come
    back as one item per track, so the URL tab's picker can choose which
    songs to queue; when the link cannot be resolved a single placeholder
    item keeps the queue flowing.
    """
    info = parse_apple_url(url)
    if info is None:
        raise RuntimeError(f"Not an Apple Music URL: {url}")
    media_type = info["media_type"]
    if media_type in _UNSUPPORTED_MEDIA_TYPES:
        raise RuntimeError(
            "blindDL supports Apple Music songs, albums, and playlists only.")
    storefront = _storefront_for(info, config)
    if info.get("library"):
        if media_type == "song" or info.get("sub_id"):
            items, title = _library_song_items(info, config)
            return items, title
        items = _library_collection_items(info, config, storefront)
        if items:
            return items, items[0].get("collection_title") or f"Apple Music {media_type}"
        raise RuntimeError(
            "Could not resolve that Apple Music library link. Check your "
            "Apple Music cookies and try the catalog link instead.")
    if media_type == "song" or info.get("sub_id"):
        media_id = info["sub_id"] or info["media_id"]
        item = _lookup_song_item(
            media_id, url, storefront) or _placeholder_item(url, "song")
        return [item], item["title"]
    items = _collection_items(info, url, config)
    if not items:
        # iTunes lookup does not know playlist ids; fall back to the catalog
        # API with an anonymous developer token.
        items = _catalog_collection_items(info, config)
    if items:
        # A playlist's songs each name their own album, not the playlist.
        return items, (items[0].get("collection_title") or items[0].get("album")
                       or f"Apple Music {media_type}")
    item = _placeholder_item(url, media_type)
    return [item], item["title"]


def _anonymous_api(storefront="us"):
    """Apple Music catalog API with an anonymous developer token.

    The token is generated client-side from the music.apple.com bundle, so
    catalog lookups (playlist/album track lists) work without cookies.
    """
    from musicdl.modules.utils import appleutils

    return appleutils.AppleMusicClientAPIUtils.create(
        storefront=_normalise_storefront(storefront), language="en-US")


def _catalog_collection_items(info, config=None):
    """Resolve an album/playlist link to its tracks via the catalog API.

    Used when the iTunes lookup API cannot answer (playlist ids are
    ``pl.*`` and unknown to it). Returns [] when the link cannot be
    resolved, so the caller can fall back to a placeholder item.
    """
    storefront = _storefront_for(info, config)
    try:
        api = _anonymous_api(storefront)
    except Exception:  # noqa: BLE001 - network/token failure
        return []
    try:
        storefronts = _catalog_storefronts(storefront)
        if info["media_type"] == "playlist":
            playlist = _with_storefront_fallback(
                api,
                lambda: api.getplaylist(info["media_id"], limit_tracks=300),
                storefronts,
            )
            data = playlist.get("data") or []
            if not data:
                return []
            collection = _complete_collection_tracks(api, data[0])
        else:
            collection = _catalog_album(api, info["media_id"],
                                        storefronts=storefronts)
    except Exception:  # noqa: BLE001 - not found, restricted, offline
        return []
    return _collection_to_items(collection, storefront)


def _collection_to_items(collection, storefront="us"):
    """Turn a catalog collection resource into queue-ready track rows."""
    storefront = _normalise_storefront(storefront)
    name = _attr(collection, "name")
    items = []
    for track in _relationships_tracks(collection):
        track_id = _track_id(track)
        if not track_id:
            continue
        item = _amp_track_item(track, track_id, storefront, name)
        item["collection_title"] = name
        items.append(item)
    return items


def _amp_track_item(track, track_id, storefront="us", album_name=""):
    attrs = track.get("attributes") or {}
    storefront = _normalise_storefront(storefront)
    return {
        "id": f"applemusic:{track_id}",
        "kind": "applemusic",
        "title": attrs.get("name") or "Unknown title",
        "artist": attrs.get("artistName") or "",
        "album": attrs.get("albumName") or album_name or "",
        "source": _SEARCH_SOURCE,
        "duration_s": int(attrs.get("durationInMillis") or 0) // 1000,
        "url": f"https://music.apple.com/{storefront}/song/{track_id}",
        "preview_url": (attrs.get("previews") or [{}])[0].get("url") or "",
        "artwork_url": _amp_artwork_url(attrs.get("artwork")),
    }


def _library_collection(api, media_type, media_id):
    """Fetch a logged-in library item with its catalog links/tracks."""
    endpoint = {"song": "songs", "album": "albums",
                "playlist": "playlists"}[media_type]
    include = "catalog" if media_type == "song" else "catalog,tracks"
    params = {"include": include, "extend": "extendedAssetUrls",
              "l": getattr(api, "language", "en-US")}
    if media_type != "song":
        params.update({"limit[tracks]": 100})
    response = api.client.get(
        f"{_AMP_API_URL}/v1/me/library/{endpoint}/{media_id}",
        params=params,
    )
    response.raise_for_status()
    data = response.json().get("data") or []
    if not data:
        raise RuntimeError("Apple Music returned no library item.")
    collection = data[0]
    if media_type != "song":
        _complete_collection_tracks(api, collection)
    return collection


def _library_catalog_id(resource):
    """The catalog id of a library resource or track, if it has one."""
    attrs = resource.get("attributes") or {}
    play_params = attrs.get("playParams") or {}
    if play_params.get("catalogId"):
        return str(play_params["catalogId"])
    catalog = ((resource.get("relationships") or {})
               .get("catalog") or {})
    data = catalog.get("data") or []
    if data and data[0].get("id"):
        return str(data[0]["id"])
    return None


def _library_song_items(info, config):
    api, _itunes = _authenticated_api(config)
    song = _library_collection(api, "song",
                               info.get("sub_id") or info["media_id"])
    catalog_id = _library_catalog_id(song)
    if not catalog_id:
        raise RuntimeError(
            "That Apple Music library track has no catalog match, so it "
            "cannot be downloaded.")
    storefront = _storefront_for(info, config)
    try:
        catalog_song = _catalog_song(api, catalog_id)
    except Exception:  # noqa: BLE001 - fall back to an iframe-free row
        row = _placeholder_item(info["url"], "song")
        row["url"] = f"https://music.apple.com/{storefront}/song/{catalog_id}"
        return [row], row["title"]
    item = _amp_track_item(catalog_song, catalog_id, storefront,
                           _attr(catalog_song, "albumName"))
    return [item], item["title"]


def _library_collection_items(info, config, storefront="us"):
    api, _itunes = _authenticated_api(config)
    collection = _library_collection(api, info["media_type"], info["media_id"])
    storefront = _storefront_for(info, config)
    name = _attr(collection, "name")
    items = []
    for track in _relationships_tracks(collection):
        catalog_id = _library_catalog_id(track)
        if not catalog_id:
            continue
        item = _amp_track_item(track, catalog_id, storefront, name)
        item["collection_title"] = name
        items.append(item)
    return items


# -- downloading -----------------------------------------------------------


def _cookies_from_file(path):
    """Parse a Netscape cookies.txt into a {name: value} dict.

    Handles both plain cookies and the ``#HttpOnly_``-prefixed lines modern
    exporters write.
    """
    cookies = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                if line.startswith("#"):
                    if not line.startswith("#HttpOnly_"):
                        continue
                fields = line.split("\t")
                if len(fields) < 7:
                    continue
                name = fields[5].strip()
                value = fields[6].strip()
                if name:
                    cookies[name] = value
    except OSError as exc:
        raise RuntimeError(
            f"Could not read the Apple Music cookies file: {exc}") from exc
    return cookies


def _authenticated_api(config):
    """Build the authenticated Apple Music API and iTunes metadata client.

    Raises a RuntimeError with a user-actionable message when the cookies
    file is missing or does not carry a media-user-token.
    """
    from musicdl.modules.utils import appleutils

    cookies_path = str((config or {}).get("apple_music_cookies") or "")
    if not cookies_path:
        raise RuntimeError(
            "No Apple Music cookies file configured. Export your browser "
            "cookies while logged in at music.apple.com (Settings, Accounts, "
            "Apple Music, Copy from browser), then set the path in Settings.")
    if not os.path.isfile(cookies_path):
        raise RuntimeError(
            f"Apple Music cookies file not found: {cookies_path}. Set the "
            "path again in Settings, or clear the setting to download free "
            "without cookies.")
    cookies = _cookies_from_file(cookies_path)
    if not cookies.get("media-user-token"):
        raise RuntimeError(
            "Your Apple Music cookies file has no media-user-token. Export "
            "fresh cookies while logged in at music.apple.com.")
    try:
        api = appleutils.AppleMusicClientAPIUtils.createfromnetscapecookies(
            cookies=cookies, language="en-US")
    except Exception as exc:  # noqa: BLE001 - expired or revoked token
        raise RuntimeError(
            f"Apple Music sign-in failed: {exc}") from exc
    api.storefront = _normalise_storefront(
        getattr(api, "storefront", None) or _config_storefront(config), "us")
    itunes_api = None
    try:
        itunes_api = appleutils.AppleMusicClientItunesApiUtils(
            storefront=api.storefront or "us", language=api.language)
    except Exception:  # noqa: BLE001 - metadata dates are a nice-to-have
        itunes_api = None
    return api, itunes_api


def _catalog_storefronts(*values):
    """Storefronts to try for a catalog lookup, in order."""
    result = []
    for value in values:
        storefront = _normalise_storefront(value, None)
        if storefront and storefront not in result:
            result.append(storefront)
    if "us" not in result:
        result.append("us")
    return result


def _with_storefront_fallback(api, fetch, storefronts):
    """Call *fetch* across storefronts when Apple answers 404."""
    original = getattr(api, "storefront", None)
    last_error = None
    for storefront in storefronts:
        api.storefront = storefront
        try:
            return fetch()
        except requests.HTTPError as exc:
            response = getattr(exc, "response", None)
            if getattr(response, "status_code", None) != 404:
                raise
            last_error = exc
    if original is not None:
        api.storefront = original
    if last_error is not None:
        raise last_error
    raise RuntimeError("Apple Music catalog item was not found.")


def _catalog_song(api, media_id, storefronts=None):
    def fetch():
        return api.getsong(str(media_id))

    song = (_with_storefront_fallback(api, fetch, storefronts)
            if storefronts else fetch())
    data = song.get("data") or []
    if not data:
        raise RuntimeError("Apple Music returned no song.")
    return data[0]


def _catalog_album(api, album_id, storefronts=None):
    """Fetch an album resource with its track list.

    ``getalbum`` does not request the tracks relationship, so this asks the
    catalog endpoint for ``include[tracks]`` and returns the unwrapped
    album resource.
    """
    def fetch():
        response = api.client.get(
            f"{_AMP_API_URL}/v1/catalog/{api.storefront}/albums/{album_id}",
            params={
                "include[tracks]": "data",
                "extend": "extendedAssetUrls",
                "l": api.language,
            },
        )
        response.raise_for_status()
        data = response.json().get("data") or []
        if not data:
            raise RuntimeError("Apple Music returned no album.")
        return data[0]

    album = (_with_storefront_fallback(api, fetch, storefronts)
             if storefronts else fetch())
    return _complete_collection_tracks(api, album)


def _complete_collection_tracks(api, collection):
    """Follow a playlist/album track relationship's next links."""
    relationships = collection.get("relationships") or {}
    tracks_rel = relationships.get("tracks")
    if not isinstance(tracks_rel, dict):
        return collection
    tracks = list(tracks_rel.get("data") or [])
    next_uri = tracks_rel.get("next")
    pages = 0
    seen_next = set()
    while next_uri and pages < 1000:
        if next_uri in seen_next:
            break
        seen_next.add(next_uri)
        pages += 1
        try:
            page = api.getextendedapidata(next_uri, limit=100)
        except Exception as exc:  # noqa: BLE001 - keep tracks already found
            _LOG.warning("Apple Music track paging stopped: %s", exc)
            break
        more = page.get("data") or []
        if not more:
            break
        tracks.extend(more)
        next_uri = page.get("next")
    tracks_rel["data"] = tracks
    tracks_rel.pop("next", None)
    return collection


def _relationships_tracks(collection):
    return ((collection.get("relationships") or {})
            .get("tracks", {}).get("data", []) or [])


def _collection_with_track_metadata(collection, old_track, new_track):
    """A shallow collection copy whose track list holds *new_track*.

    appleutils finds a playlist track by identity inside the collection's
    track list. The backend fetches each track afresh for full metadata, so
    the copy keeps that lookup working without mutating the collection.
    """
    if collection is None or old_track is new_track:
        return collection
    relationships = collection.get("relationships") or {}
    tracks_rel = relationships.get("tracks")
    if not isinstance(tracks_rel, dict):
        return collection
    old_id = old_track.get("id")
    replaced = False
    data = []
    for entry in tracks_rel.get("data") or []:
        if entry is old_track or (old_id and entry.get("id") == old_id):
            data.append(new_track)
            replaced = True
        else:
            data.append(entry)
    if not replaced:
        return collection
    new_relationships = dict(relationships)
    new_tracks_rel = dict(tracks_rel)
    new_tracks_rel["data"] = data
    new_relationships["tracks"] = new_tracks_rel
    new_collection = dict(collection)
    new_collection["relationships"] = new_relationships
    return new_collection


def _track_id(track):
    play_params = (track.get("attributes") or {}).get("playParams") or {}
    catalog_id = play_params.get("catalogId")
    if catalog_id:
        return catalog_id
    catalog = ((track.get("relationships") or {}).get("catalog") or {})
    data = catalog.get("data") or []
    if data and data[0].get("id"):
        return data[0]["id"]
    return track.get("id")


def _attr(resource, name):
    return (resource.get("attributes") or {}).get(name) or ""


def _safe_name(name, fallback="Unknown"):
    # Mirror creator_backend._safe_component (read-only there): strip
    # illegal/control chars, collapse whitespace, strip dots/spaces and
    # reject reserved names, so ".." can never traverse.
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(name or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")[:150].rstrip(" .")
    if not cleaned or cleaned.upper() in {
            "CON", "PRN", "AUX", "NUL",
            *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10)),
    }:
        return fallback
    return cleaned


def _unique_out_path(path):
    """A path that does not overwrite an existing file: 'Name (2).ext'."""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    number = 2
    while os.path.exists(f"{stem} ({number}){ext}"):
        number += 1
    return f"{stem} ({number}){ext}"


def _check_cancelled(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Cancelled.")


_FFMPEG_DECRYPTION_KEYS_SUPPORT = None


def _ffmpeg_supports_decryption_keys():
    """Whether this ffmpeg accepts the CENC KID=KEY dictionary option."""
    global _FFMPEG_DECRYPTION_KEYS_SUPPORT
    if _FFMPEG_DECRYPTION_KEYS_SUPPORT is not None:
        return _FFMPEG_DECRYPTION_KEYS_SUPPORT
    try:
        completed = subprocess.run(
            ["ffmpeg", "-hide_banner", "-h", "demuxer=mov"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        text = (completed.stdout or "") + (completed.stderr or "")
        _FFMPEG_DECRYPTION_KEYS_SUPPORT = "-decryption_keys" in text
    except (OSError, subprocess.SubprocessError):
        # Treated as old this once: a busy machine can time out the question.
        return False
    return _FFMPEG_DECRYPTION_KEYS_SUPPORT


def _download_stream(stream_url, decryption_key, out_path, cancel_event=None,
                     decryption_kid=None):
    """Download, decrypt, and remux one Apple Music CENC stream to M4A.

    Apple's AAC stream is a fragmented MP4 served over HLS and encrypted
    with CENC (EXT-X-KEY METHOD=ISO-23001-7), so there is no AES-128 key for
    ffmpeg's HLS demuxer to apply. Instead yt-dlp's HLS downloader first
    assembles the encrypted fragments (init segment and byteranges) into one
    MP4, then ffmpeg's MOV demuxer decrypts it with a decryption key and
    remuxes it. Both tools ship with blindDL.
    """
    from yt_dlp import YoutubeDL
    from yt_dlp.downloader.hls import HlsFD

    tmp_dir = tempfile.mkdtemp(prefix="blinddl-am-")
    encrypted_path = os.path.join(tmp_dir, "encrypted.mp4")
    try:
        _check_cancelled(cancel_event)
        options = {
            "quiet": True,
            "no_warnings": True,
            "overwrites": True,
            "noprogress": True,
            "nopart": True,
            "allow_unplayable_formats": True,
            "concurrent_fragment_downloads": 8,
        }
        if cancel_event is not None:
            options["progress_hooks"] = [
                lambda _info: _check_cancelled(cancel_event)
            ]
        with YoutubeDL(options) as ydl:
            downloader = HlsFD(ydl, ydl.params)
            success, _ = downloader.download(
                encrypted_path,
                {"url": stream_url, "ext": "mp4", "protocol": "m3u8"},
            )
        if not success or not os.path.isfile(encrypted_path):
            raise RuntimeError("Apple Music stream download failed.")
        _check_cancelled(cancel_event)
        command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        if decryption_key:
            if decryption_kid:
                command += ["-decryption_keys",
                            f"{decryption_kid}={decryption_key}"]
            else:
                command += ["-decryption_key", decryption_key]
        command += ["-i", encrypted_path, "-c", "copy", "-movflags",
                    "+faststart", out_path]
        _run_ffmpeg(
            command, "ffmpeg could not decode the Apple Music stream")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _run_ffmpeg(command, what):
    """Run an ffmpeg command, turning failures into user-facing errors."""
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=1800,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError:
        raise RuntimeError(
            "ffmpeg was not found; blindDL needs it for Apple Music "
            "downloads.") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{what} timed out.") from None
    if completed.returncode != 0:
        # The output comes last; half of one must not pass for a song.
        try:
            os.remove(command[-1])
        except OSError:
            pass
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(f"{what}: {detail[-400:]}")


def _convert_m4a_to_mp3(m4a_path, mp3_path, output_format):
    """Re-encode a tagged M4A to MP3, carrying tags and cover art.

    ffmpeg copies the M4A's tags and attached picture into ID3 (verified:
    TIT2/TPE1/TALB/TRCK/TCON/TCOM and an APIC frame all survive), so the
    finished file needs no further tagging.
    """
    command = (["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", m4a_path, "-map_metadata", "0", "-id3v2_version", "3",
                "-c:v", "copy", "-c:a", "libmp3lame"]
               + list(output_format["ffmpeg_args"]) + [mp3_path])
    _run_ffmpeg(command, "ffmpeg could not convert the Apple Music track "
                         "to MP3")


def _write_tags(out_path, item, isrc=None):
    """Tag the finished M4A and embed cover art and synced lyrics."""
    from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm

    try:
        tags = MP4(out_path)
        if item.media_tags is not None:
            tags.update(item.media_tags.asmp4tags())
        if isrc:
            tags["----:com.apple.iTunes:ISRC"] = [
                MP4FreeForm(str(isrc).encode("utf-8"))]
        cover_url = item.cover_url
        if cover_url:
            try:
                response = requests.get(cover_url, timeout=30)
                response.raise_for_status()
                tags["covr"] = [
                    MP4Cover(response.content,
                             imageformat=MP4Cover.FORMAT_JPEG)
                ]
            except (requests.RequestException, OSError):
                pass
        tags.save()
    except Exception:  # noqa: BLE001 - a tagging failure must not lose audio
        pass


def _write_lrc(out_path, item):
    """Write the synced-lyrics sidecar next to the finished file."""
    if item.lyrics is None or not item.lyrics.synced:
        return out_path
    try:
        with open(os.path.splitext(out_path)[0] + ".lrc", "w",
                  encoding="utf-8", newline="\n") as handle:
            handle.write(item.lyrics.synced)
    except OSError:
        pass


def _tidal_manifest_should_retry(exc):
    """Whether a TIDAL manifest error is a transient gateway reply."""
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status is not None:
        return status in (403, 429)
    text = str(exc)
    return any(code in text for code in ("403", "429"))


def _tidal_manifest(track_id, attempts=4):
    """A full TIDAL manifest, retrying the public gateway's 403/429 replies."""
    last_error = None
    for attempt in range(attempts):
        try:
            return tidal_backend.manifest_url(track_id)
        except Exception as exc:  # noqa: BLE001 - retried before giving up
            last_error = exc
            if attempt + 1 >= attempts or not _tidal_manifest_should_retry(exc):
                break
            time.sleep(min(8.0, 1.5 * (2 ** attempt)))
    raise last_error


def _best_youtube_match(items, expected_s):
    """Pick the YouTube result whose duration is closest to the Apple track."""
    ranked = _rank_youtube_matches(items, expected_s)
    return ranked[0] if ranked else None


def _rank_youtube_matches(items, expected_s):
    """YouTube results, the closest-length and closest-text match first."""
    candidates = [item for item in (items or []) if item.get("url")]

    def rank(item):
        duration = item.get("duration")
        if isinstance(duration, (int, float)) and duration > 0:
            if expected_s:
                return (0, abs(duration - expected_s))
            return (0, duration)
        return (1, 0)

    ranked = sorted(candidates, key=rank)
    if not expected_s:
        return ranked
    # A result whose length is far from the Apple track is usually a full
    # album, a concert or a different song; keep them out of the fallback so
    # a failed first match cannot save the wrong audio.
    tolerance = max(15, int(expected_s * 0.2))
    close = [item for item in ranked
             if not isinstance(item.get("duration"), (int, float))
             or item.get("duration") <= 0
             or abs(item["duration"] - expected_s) <= tolerance]
    return close


def _youtube_queries(attrs):
    """Search phrases for an Apple Music track, most specific first."""
    title = (attrs.get("name") or "").strip()
    artist = (attrs.get("artistName") or "").strip()
    album = (attrs.get("albumName") or "").strip()
    queries = []
    for parts in ((artist, title), (title, artist), (artist, title, album)):
        query = " - ".join(part for part in parts if part)
        if query and query not in queries:
            queries.append(query)
    return queries


def _tidal_free_source(isrc, temp_dir, cancel_event, progress_cb=None):
    """Download the free TIDAL FLAC matching *isrc* into *temp_dir*."""
    track = tidal_backend.track_for_isrc(isrc)
    if track is None:
        raise RuntimeError("This recording is not on TIDAL.")
    manifest = _tidal_manifest(track["id"])
    dest = os.path.join(temp_dir, "tidal.flac")
    tidal_backend._ffmpeg_copy(
        manifest, dest, track.get("duration") or 0, progress_cb, cancel_event)
    if not os.path.isfile(dest) or os.path.getsize(dest) <= 0:
        raise RuntimeError("TIDAL produced an empty FLAC file.")
    return dest


def _flacmusic_free_source(attrs, temp_dir, cancel_event, progress_cb=None):
    """Download the free FlacMusic lossless match into *temp_dir*."""
    return flacmusic_backend.download_for_attrs(
        attrs, temp_dir, cancel_event, progress_cb)


def _youtube_free_source(attrs, temp_dir, cancel_event, config=None):
    """Download the best YouTube Music match for an Apple Music track.

    A single top result can be age-restricted, blocked, or the wrong video;
    when its download fails, the next closest result and the next search
    phrase are tried before the track is reported as failed.
    """
    queries = _youtube_queries(attrs)
    if not queries:
        raise RuntimeError("There is not enough metadata to search YouTube Music.")
    cookie_opts = {
        "cookies_from_browser": (config or {}).get("cookies_from_browser"),
        "cookies_file": (config or {}).get("cookies_file"),
    }
    expected = int(attrs.get("durationInMillis") or 0) // 1000
    errors = []
    for query in queries:
        _check_cancelled(cancel_event)
        try:
            items, _title = ytdlp_backend.extract_flat(
                f"ytsearch5:{query}", **cookie_opts)
        except Exception as exc:  # noqa: BLE001 - try the next phrase
            errors.append(str(exc))
            continue
        ranked = _rank_youtube_matches(items, expected)
        if not ranked:
            errors.append(f"no match for {query}")
            continue
        for chosen in ranked[:5]:
            _check_cancelled(cancel_event)
            try:
                path = ytdlp_backend.download(
                    chosen["url"], temp_dir, audio_only=True,
                    audio_format=ytdlp_backend.ORIGINAL_FORMAT,
                    cancel_event=cancel_event, **cookie_opts)
            except ytdlp_backend.DownloadCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - try the next result
                errors.append(str(exc))
                continue
            if not path or not os.path.isfile(path) or os.path.getsize(path) <= 0:
                errors.append("YouTube Music produced an empty file.")
                continue
            return path
    detail = errors[-1] if errors else "no usable result"
    raise RuntimeError(detail)


def _convert_free_audio(source, out_path, audio_format):
    """Convert a free recording into the Apple Music format the user chose."""
    output_format = (APPLE_OUTPUT_FORMATS.get(audio_format)
                     or APPLE_OUTPUT_FORMATS["m4a"])
    if output_format["ext"] == "m4a":
        codec = (["-c:a", "alac"] if audio_format == "alac"
                 else ["-c:a", "aac", "-b:a", "256k"])
        command = (["ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-nostdin", "-y", "-i", source, "-vn"]
                   + codec + ["-movflags", "+faststart", out_path])
        what = "ffmpeg could not convert the free Apple Music track to M4A"
    else:
        command = (["ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-nostdin", "-y", "-i", source, "-vn",
                    "-c:a", "libmp3lame"]
                   + list(output_format["ffmpeg_args"]) + [out_path])
        what = "ffmpeg could not convert the free Apple Music track to MP3"
    _run_ffmpeg(command, what)


def _free_cover_bytes(attrs):
    url = _amp_artwork_url(attrs.get("artwork"), 1200)
    if not url:
        return None
    try:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        return response.content
    except requests.RequestException:
        return None


def _write_free_tags(out_path, attrs):
    """Write Apple catalogue tags and cover art into a free download."""
    try:
        cover = _free_cover_bytes(attrs)
        title = attrs.get("name") or ""
        artist = attrs.get("artistName") or ""
        album = attrs.get("albumName") or ""
        album_artist = attrs.get("albumArtistName") or artist
        track = int(attrs.get("trackNumber") or 0)
        track_total = int(attrs.get("trackCount") or 0)
        disc = int(attrs.get("discNumber") or 0)
        disc_total = int(attrs.get("discCount") or 0)
        date = attrs.get("releaseDate") or ""
        genre = next((g for g in attrs.get("genreNames") or []
                      if g and str(g).lower() != "music"), "")
        composer = attrs.get("composerName") or ""
        copyright_ = attrs.get("copyright") or ""
        isrc = attrs.get("isrc") or ""
        ext = os.path.splitext(out_path)[1].lower()
        if ext == ".m4a":
            from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm

            tags = MP4(out_path)
            if isrc:
                tags["----:com.apple.iTunes:ISRC"] = [
                    MP4FreeForm(str(isrc).encode("utf-8"))]
            if title:
                tags["\xa9nam"] = [title]
            if artist:
                tags["\xa9ART"] = [artist]
            if album:
                tags["\xa9alb"] = [album]
            if album_artist:
                tags["aART"] = [album_artist]
            if date:
                tags["\xa9day"] = [date]
            if genre:
                tags["\xa9gen"] = [genre]
            if composer:
                tags["\xa9wrt"] = [composer]
            if copyright_:
                tags["cprt"] = [copyright_]
            if track or track_total:
                tags["trkn"] = [(track, track_total)]
            if disc or disc_total:
                tags["disk"] = [(disc, disc_total)]
            if cover:
                tags["covr"] = [
                    MP4Cover(cover, imageformat=MP4Cover.FORMAT_JPEG)]
            tags.save()
        elif ext == ".mp3":
            from mutagen.id3 import (APIC, ID3, TALB, TCON, TDRC, TIT2,
                                     TPE1, TPE2, TPOS, TRCK, TSRC)

            try:
                tags = ID3(out_path)
            except Exception:  # noqa: BLE001 - no ID3 header yet
                tags = ID3()
            if title:
                tags.add(TIT2(encoding=3, text=title))
            if artist:
                tags.add(TPE1(encoding=3, text=artist))
            if album:
                tags.add(TALB(encoding=3, text=album))
            if album_artist:
                tags.add(TPE2(encoding=3, text=album_artist))
            if date:
                tags.add(TDRC(encoding=3, text=date))
            if genre:
                tags.add(TCON(encoding=3, text=genre))
            if composer:
                from mutagen.id3 import TCOM
                tags.add(TCOM(encoding=3, text=composer))
            if track or track_total:
                tags.add(TRCK(encoding=3,
                              text=f"{track}/{track_total}" if track_total
                              else str(track)))
            if disc or disc_total:
                tags.add(TPOS(encoding=3,
                              text=f"{disc}/{disc_total}" if disc_total
                              else str(disc)))
            if isrc:
                tags.add(TSRC(encoding=3, text=isrc))
            if cover:
                tags.add(APIC(encoding=3, mime="image/jpeg", type=3,
                              desc="Cover", data=cover))
            tags.update_to_v23()
            tags.save(out_path, v2_version=3)
        else:
            return
    except Exception:  # noqa: BLE001 - a tagging failure must not lose audio
        pass


def _download_free_song(metadata, target_dir, audio_format="m4a",
                        cancel_event=None, config=None, progress_cb=None,
                        status_cb=None):
    """Save one Apple Music track free from TIDAL, FlacMusic or YouTube."""
    attrs = metadata.get("attributes") or {}

    def report_status(text):
        if status_cb is not None:
            status_cb(text)

    def report_progress(fraction):
        if progress_cb is not None:
            progress_cb(fraction, 1.0)

    def report_span(start, end):
        def report(done, total):
            if not total:
                return
            fraction = max(0.0, min(1.0, float(done) / float(total)))
            report_progress(start + (end - start) * fraction)
        return report
    title = attrs.get("name") or "Unknown title"
    track_no = attrs.get("trackNumber")
    if track_no:
        try:
            title = f"{int(track_no):02d} {title}"
        except (TypeError, ValueError):
            pass
    output_format = (APPLE_OUTPUT_FORMATS.get(audio_format)
                     or APPLE_OUTPUT_FORMATS["m4a"])
    os.makedirs(target_dir, exist_ok=True)
    out_path = _unique_out_path(os.path.join(
        target_dir, f"{_safe_name(title)}.{output_format['ext']}"))
    tmp_dir = tempfile.mkdtemp(prefix="blinddl-am-free-")
    try:
        errors = []
        source = None
        report_status("Checking TIDAL...")
        report_progress(0.05)
        try:
            isrc = str(attrs.get("isrc") or "").strip()
            if not isrc:
                raise RuntimeError("Apple Music gave no ISRC for this track.")
            if progress_cb is None:
                source = _tidal_free_source(isrc, tmp_dir, cancel_event)
            else:
                source = _tidal_free_source(
                    isrc, tmp_dir, cancel_event,
                    progress_cb=report_span(0.12, 0.68))
            report_progress(0.7)
        except ytdlp_backend.DownloadCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - YouTube is the fallback
            if cancel_event is not None and cancel_event.is_set():
                raise
            errors.append(f"TIDAL: {exc}")
        if source is None:
            report_status("Checking FlacMusic...")
            report_progress(0.15)
            try:
                if progress_cb is None:
                    source = _flacmusic_free_source(attrs, tmp_dir, cancel_event)
                else:
                    source = _flacmusic_free_source(
                        attrs, tmp_dir, cancel_event,
                        progress_cb=report_span(0.18, 0.68))
                report_progress(0.7)
            except ytdlp_backend.DownloadCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - YouTube is the last fallback
                if cancel_event is not None and cancel_event.is_set():
                    raise
                errors.append(f"FlacMusic: {exc}")
        if source is None:
            report_status("Checking YouTube Music...")
            report_progress(0.3)
            try:
                source = _youtube_free_source(
                    attrs, tmp_dir, cancel_event, config)
                report_progress(0.7)
            except ytdlp_backend.DownloadCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - reported below
                if cancel_event is not None and cancel_event.is_set():
                    raise
                errors.append(f"YouTube Music: {exc}")
        if source is None:
            raise RuntimeError(
                "No free recording was found (" + "; ".join(errors) + ").")
        _check_cancelled(cancel_event)
        report_status("Converting audio...")
        report_progress(0.8)
        _convert_free_audio(source, out_path, audio_format)
        if not os.path.isfile(out_path) or os.path.getsize(out_path) <= 0:
            raise RuntimeError(
                "The free Apple Music download produced an empty file.")
        report_status("Writing tags...")
        report_progress(0.95)
        _write_free_tags(out_path, attrs)
        return out_path
    except BaseException:
        try:
            os.remove(out_path)
        except OSError:
            pass
        raise
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _download_song(api, itunes_api, metadata, playlist_metadata, target_dir,
                   cancel_event=None, audio_format="m4a"):
    """Download one song's HLS stream, decrypt it, tag it, and save it.

    Apple still serves legacy AAC through Widevine and also modern AAC/ALAC
    through CENC. The backend tries modern AAC first, falls back to legacy
    AAC, and uses the CENC KID=KEY form when ffmpeg supports it. The stream
    always decrypts to an M4A first; with an MP3 format the tagged M4A is
    re-encoded through ffmpeg's LAME encoder and the M4A is removed.
    """
    from musicdl.modules.utils import appleutils

    output_format = (APPLE_OUTPUT_FORMATS.get(audio_format)
                     or APPLE_OUTPUT_FORMATS["m4a"])
    if audio_format == "alac":
        codecs = [appleutils.SongCodec.ALAC]
    else:
        codecs = [appleutils.SongCodec.AAC, appleutils.SongCodec.AAC_LEGACY]
    errors = []
    for codec in codecs:
        _check_cancelled(cancel_event)
        out_path = None
        try:
            try:
                item = appleutils.AppleMusicClientDownloadSongUtils.getdownloaditem(
                    song_metadata=metadata,
                    playlist_metadata=playlist_metadata,
                    codec=codec,
                    apple_music_api=api,
                    itunes_api=itunes_api,
                    use_wrapper=False,
                )
            except Exception as exc:  # noqa: BLE001 - surfaced to the queue
                raise RuntimeError(
                    f"Could not prepare the Apple Music track: {exc}") from exc
            stream = item.stream_info.audio_track if item.stream_info else None
            if stream is None or not stream.stream_url:
                raise RuntimeError("Apple Music returned no playable stream.")
            key_info = (item.decryption_key.audio_track
                        if item.decryption_key else None)
            decryption_key = getattr(key_info, "key", None)
            decryption_kid = getattr(key_info, "kid", None)
            if decryption_kid and not _ffmpeg_supports_decryption_keys():
                raise RuntimeError(
                    "This ffmpeg is too old to decrypt the modern Apple "
                    "Music stream; update ffmpeg or use gamdl 5.")
            tags = item.media_tags
            title = _attr(metadata, "name") or "Unknown title"
            track_no = getattr(tags, "track", None) if tags is not None else None
            if track_no:
                title = f"{int(track_no):02d} {title}"
            out_path = _unique_out_path(os.path.join(
                target_dir,
                f"{_safe_name(title)}.{output_format['ext']}"))
            _check_cancelled(cancel_event)
            if output_format["ext"] == "m4a":
                _download_stream(stream.stream_url, decryption_key, out_path,
                                 cancel_event, decryption_kid=decryption_kid)
                if not os.path.isfile(out_path) or os.path.getsize(out_path) <= 0:
                    raise RuntimeError("Apple Music produced an empty file.")
                _write_tags(out_path, item, _attr(metadata, "isrc"))
                _write_lrc(out_path, item)
                return out_path
            # MP3 output: decrypt and tag a temporary M4A, then re-encode it.
            tmp_dir = tempfile.mkdtemp(prefix="blinddl-am-out-")
            m4a_path = os.path.join(tmp_dir, "track.m4a")
            try:
                _download_stream(stream.stream_url, decryption_key, m4a_path,
                                 cancel_event, decryption_kid=decryption_kid)
                if not os.path.isfile(m4a_path) or os.path.getsize(m4a_path) <= 0:
                    raise RuntimeError("Apple Music produced an empty file.")
                _write_tags(m4a_path, item, _attr(metadata, "isrc"))
                _check_cancelled(cancel_event)
                _convert_m4a_to_mp3(m4a_path, out_path, output_format)
                if not os.path.isfile(out_path) or os.path.getsize(out_path) <= 0:
                    raise RuntimeError("Apple Music produced an empty MP3.")
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            _write_lrc(out_path, item)
            return out_path
        except Exception as exc:  # noqa: BLE001 - try the next codec
            if cancel_event is not None and cancel_event.is_set():
                raise
            errors.append(f"{codec.value}: {exc}")
            if out_path and os.path.isfile(out_path):
                try:
                    os.remove(out_path)
                except OSError:
                    pass
    raise RuntimeError(
        "Could not download the Apple Music track: " + "; ".join(errors[-2:]))


def download(url, out_dir, config=None, progress_cb=None, cancel_event=None,
             status_cb=None):
    """Download an Apple Music song, album, or playlist in-process.

    A configured Apple Music cookies file with a media-user-token (an active
    subscription) downloads from Apple's own stream. With no cookies file
    set, the same catalogue metadata drives the free fallback: TIDAL's
    lossless recording by ISRC, FlacMusic's free lossless match, then a
    YouTube Music match. A single song lands in ``out_dir``; album and
    playlist tracks land in a subfolder named after the release.
    """
    os.makedirs(out_dir, exist_ok=True)
    info = parse_apple_url(url)
    if info is None:
        raise RuntimeError(f"Not an Apple Music URL: {url}")
    media_type = info["media_type"]
    if media_type in _UNSUPPORTED_MEDIA_TYPES:
        raise RuntimeError(
            "blindDL supports Apple Music songs, albums, and playlists only.")
    audio_format = str((config or {}).get("apple_music_format") or "m4a")
    if audio_format not in APPLE_OUTPUT_FORMATS:
        audio_format = "m4a"
    cookies_path = str((config or {}).get("apple_music_cookies") or "")
    cookies_misconfigured = bool(cookies_path) and not os.path.isfile(cookies_path)
    if audio_format in ("m4a", "alac") and not cookies_misconfigured:
        from . import gamdl_backend

        if gamdl_backend.available(config):
            return gamdl_backend.download(
                url, out_dir, config, cancel_event=cancel_event
            )

    free_mode = not cookies_path
    if free_mode:
        if info.get("library"):
            raise RuntimeError(
                "Apple Music library links need your Apple Music cookies. "
                "Use a catalog link, or export cookies from music.apple.com "
                "(Settings, Accounts, Apple Music).")
        api = _anonymous_api(_storefront_for(info, config))
        itunes_api = None
    else:
        api, itunes_api = _authenticated_api(config)
    storefronts = _catalog_storefronts(
        getattr(api, "storefront", None), _storefront_for(info, config))
    if progress_cb is not None and (media_type == "song"
                                    or info.get("sub_id")):
        progress_cb(0, 1)
    if media_type == "song" or info.get("sub_id"):
        media_id = info["sub_id"] or info["media_id"]
        if info.get("library"):
            library_song = _library_collection(api, "song", media_id)
            catalog_id = _library_catalog_id(library_song)
            if not catalog_id:
                raise RuntimeError(
                    "That Apple Music library track has no catalog match, "
                    "so it cannot be downloaded.")
            media_id = catalog_id
        metadata = _catalog_song(api, media_id, storefronts=storefronts)
        if free_mode:
            free_callbacks = {}
            if progress_cb is not None:
                free_callbacks["progress_cb"] = progress_cb
            if status_cb is not None:
                free_callbacks["status_cb"] = status_cb
            result = _download_free_song(
                metadata, out_dir, audio_format, cancel_event, config,
                **free_callbacks)
        else:
            result = _download_song(
                api, itunes_api, metadata, None, out_dir, cancel_event,
                audio_format=audio_format,
            )
        if progress_cb is not None:
            progress_cb(1, 1)
        return result
    if info.get("library"):
        collection = _library_collection(api, media_type, info["media_id"])
        kind_name = "Album" if media_type == "album" else "Playlist"
    elif media_type == "album":
        collection = _catalog_album(api, info["media_id"],
                                    storefronts=storefronts)
        kind_name = "Album"
    else:
        playlist = _with_storefront_fallback(
            api,
            lambda: api.getplaylist(info["media_id"], limit_tracks=300),
            storefronts,
        )
        playlist_data = playlist.get("data") or []
        if not playlist_data:
            raise RuntimeError("Apple Music returned no playlist.")
        collection = _complete_collection_tracks(api, playlist_data[0])
        kind_name = "Playlist"
    tracks = _relationships_tracks(collection)
    if not tracks:
        raise RuntimeError(f"The Apple Music {kind_name.lower()} has no tracks.")
    target_dir = os.path.join(out_dir, _safe_name(
        _attr(collection, "name") or kind_name))
    os.makedirs(target_dir, exist_ok=True)
    downloaded = 0
    errors = []
    total_tracks = len(tracks)
    for index, track in enumerate(tracks):
        _check_cancelled(cancel_event)
        catalog_id = (_library_catalog_id(track) if info.get("library")
                      else _track_id(track))
        if not catalog_id:
            # A track without a catalog id cannot be fetched; skipping it
            # must not abort the rest of the album/playlist.
            _LOG.warning("Skipping Apple Music track with no catalog id")
            continue
        try:
            metadata = _catalog_song(api, catalog_id)
            if free_mode:
                free_callbacks = {}
                if progress_cb is not None:
                    free_callbacks["progress_cb"] = (
                        lambda fraction, track_index=index:
                        progress_cb(track_index + fraction, total_tracks))
                if status_cb is not None:
                    free_callbacks["status_cb"] = (
                        lambda text, track_index=index:
                        status_cb(f"Track {track_index + 1} of "
                                  f"{total_tracks}: {text}"))
                _download_free_song(
                    metadata, target_dir, audio_format, cancel_event, config,
                    **free_callbacks)
            else:
                playlist_metadata = _collection_with_track_metadata(
                    collection, track, metadata)
                _download_song(api, itunes_api, metadata, playlist_metadata,
                               target_dir, cancel_event,
                               audio_format=audio_format)
            downloaded += 1
            if progress_cb is not None:
                progress_cb(downloaded, total_tracks)
        except Exception as exc:  # noqa: BLE001 - one bad track must not stop all
            if cancel_event is not None and cancel_event.is_set():
                raise
            _LOG.warning("Apple Music track %s failed: %s", catalog_id, exc)
            errors.append(str(exc))
    if not downloaded:
        detail = errors[-1] if errors else "no track had a catalog id"
        raise RuntimeError(
            f"Could not download any track from the Apple Music "
            f"{kind_name.lower()}: {detail}")
    if progress_cb is not None:
        progress_cb(total_tracks, total_tracks)
    return target_dir


def download_track(url, out_dir, config=None, progress_cb=None,
                   cancel_event=None, status_cb=None):
    """Alias for download."""
    return download(url, out_dir, config, progress_cb, cancel_event, status_cb)

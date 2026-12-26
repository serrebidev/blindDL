# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Apple Music backend: search, URL resolution, and in-app downloads."""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from blinddl import applemusic_backend, search_kind


def _track(track_id, name, url=None, artist="Artist", album="Album",
           millis=180000):
    if url is None:
        url = f"https://music.apple.com/us/song/{track_id}"
    return {
        "trackId": track_id,
        "trackName": name,
        "artistName": artist,
        "collectionName": album,
        "trackTimeMillis": millis,
        "trackViewUrl": url,
    }


def _response(payload):
    """One requests.get answer: raises nothing, returns *payload*."""
    response = mock.Mock()
    response.raise_for_status = mock.Mock()
    response.json.return_value = payload
    return response


class AppleMusicSearchTests(unittest.TestCase):
    def test_search_returns_normalized_tracks(self):
        payload = {"results": [_track(1, "One"), _track(2, "Two")]}
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json.return_value = payload
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=response) as get:
            items = applemusic_backend.search("query")

        self.assertEqual(get.call_args.kwargs["params"]["limit"], 200)
        self.assertEqual(get.call_args.kwargs["params"]["entity"], "song")
        self.assertEqual([item["title"] for item in items], ["One", "Two"])
        self.assertEqual(items[0]["kind"], "applemusic")
        self.assertEqual(items[0]["artist"], "Artist")
        self.assertEqual(items[0]["duration_s"], 180)

    def test_search_skips_tracks_without_a_link(self):
        payload = {"results": [_track(1, "One", url=""),
                               _track(2, "Two")]}
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json.return_value = payload
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=response):
            items = applemusic_backend.search("query")

        self.assertEqual([item["title"] for item in items], ["Two"])

    def test_search_types_match_one_itunes_field(self):
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json.return_value = {"results": []}
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=response) as get:
            applemusic_backend.search("query", kind=search_kind.KIND_BEST)
            best = get.call_args.kwargs["params"]
            applemusic_backend.search("query", kind=search_kind.KIND_TRACK)
            track = get.call_args.kwargs["params"]
            applemusic_backend.search(
                "query", kind=search_kind.KIND_ARTIST,
                artist_scope=search_kind.ARTIST_SCOPE_SONGS)
            artist = get.call_args.kwargs["params"]

        # Best match sends no attribute at all, which is what makes iTunes
        # search every field rather than one of them.
        self.assertNotIn("attribute", best)
        self.assertEqual(track["attribute"], "songTerm")
        self.assertEqual(artist["attribute"], "artistTerm")
        self.assertEqual(artist["entity"], "song")

    def test_artist_scope_albums_matches_the_artist_field(self):
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json.return_value = {"results": []}
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=response) as get:
            applemusic_backend.search(
                "query", kind=search_kind.KIND_ARTIST,
                artist_scope=search_kind.ARTIST_SCOPE_ALBUMS)

        params = get.call_args.kwargs["params"]
        self.assertEqual(params["entity"], "album")
        self.assertEqual(params["attribute"], "artistTerm")

    def test_artist_scope_playlists_comes_from_the_catalog_api(self):
        api = mock.Mock()
        api.getsearchresults.return_value = {
            "results": {"playlists": {"data": [{
                "id": "pl.1",
                "attributes": {
                    "name": "Daft Punk Essentials",
                    "curatorName": "Apple Music Electronic",
                    "trackCount": 42,
                },
            }]}},
        }
        with mock.patch.object(
            applemusic_backend, "_anonymous_api", return_value=api
        ):
            items = applemusic_backend.search(
                "query", kind=search_kind.KIND_ARTIST,
                artist_scope=search_kind.ARTIST_SCOPE_PLAYLISTS)

        self.assertEqual(items[0]["kind"], "applemusic_playlist")
        self.assertEqual(items[0]["title"], "Daft Punk Essentials")
        self.assertEqual(items[0]["artist"], "Apple Music Electronic")
        self.assertEqual(items[0]["format"], "Playlist, 42 tracks")
        self.assertEqual(
            items[0]["url"], "https://music.apple.com/us/playlist/pl.1"
        )

    def test_a_playlist_search_goes_to_the_catalog_api_too(self):
        # iTunes search has no playlist entity at all, so a Playlist search
        # asks the one catalogue that can answer it rather than answering
        # with songs and calling them playlists.
        api = mock.Mock()
        api.getsearchresults.return_value = {
            "results": {"playlists": {"data": [{
                "id": "pl.9",
                "attributes": {"name": "Rainy Sunday", "trackCount": 40},
            }]}},
        }
        with mock.patch.object(
            applemusic_backend, "_anonymous_api", return_value=api
        ):
            items = applemusic_backend.search(
                "rainy sunday", kind=search_kind.KIND_PLAYLIST)

        self.assertTrue(
            applemusic_backend.supports_kind(search_kind.KIND_PLAYLIST))
        self.assertEqual(api.getsearchresults.call_args.kwargs["types"],
                         "playlists")
        self.assertEqual(items[0]["kind"], "applemusic_playlist")
        self.assertEqual(items[0]["title"], "Rainy Sunday")

    def test_album_search_returns_album_rows(self):
        payload = {"results": [{
            "collectionId": 55,
            "collectionName": "Discovery",
            "artistName": "Daft Punk",
            "trackCount": 14,
            "collectionViewUrl": "https://music.apple.com/us/album/55",
            "artworkUrl100": "https://example.test/100x100bb.jpg",
        }, {
            "collectionId": 56,
            "collectionName": "No link",
        }]}
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json.return_value = payload
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=response) as get:
            items = applemusic_backend.search(
                "discovery", kind=search_kind.KIND_ALBUM)

        self.assertEqual(get.call_args.kwargs["params"]["entity"], "album")
        self.assertEqual(get.call_args.kwargs["params"]["attribute"],
                         "albumTerm")
        # A release with no page to open cannot be downloaded, so it is left
        # out rather than listed as a row that does nothing.
        self.assertEqual([item["title"] for item in items], ["Discovery"])
        self.assertEqual(items[0]["kind"], "applemusic_album")
        self.assertEqual(items[0]["format"], "Album, 14 tracks")
        self.assertEqual(items[0]["url"],
                         "https://music.apple.com/us/album/55")
        self.assertTrue(applemusic_backend.supports_kind(
            search_kind.KIND_ALBUM))

    def test_search_returns_empty_on_error(self):
        error = applemusic_backend.requests.exceptions.ConnectionError(
            "network down"
        )
        with mock.patch.object(applemusic_backend.requests, "get",
                               side_effect=error):
            self.assertEqual(applemusic_backend.search("query"), [])


class AppleMusicUrlTests(unittest.TestCase):
    def test_parse_song_url(self):
        info = applemusic_backend.parse_apple_url(
            "https://music.apple.com/us/song/123456")
        self.assertEqual(info["media_type"], "song")
        self.assertEqual(info["media_id"], "123456")
        self.assertEqual(info["storefront"], "us")

    def test_parse_album_url_with_slug(self):
        info = applemusic_backend.parse_apple_url(
            "https://music.apple.com/ca/album/the-album/1440915329")
        self.assertEqual(info["media_type"], "album")
        self.assertEqual(info["media_id"], "1440915329")

    def test_parse_playlist_url_with_pl_id(self):
        info = applemusic_backend.parse_apple_url(
            "https://music.apple.com/us/playlist/mix/pl.f4d106fed2bd")
        self.assertEqual(info["media_type"], "playlist")
        self.assertEqual(info["media_id"], "pl.f4d106fed2bd")

    def test_parse_album_song_subid(self):
        info = applemusic_backend.parse_apple_url(
            "https://music.apple.com/us/album/a/1234?i=5678")
        self.assertEqual(info["media_type"], "album")
        self.assertEqual(info["sub_id"], "5678")

    def test_parse_itunes_store_url(self):
        info = applemusic_backend.parse_apple_url(
            "https://itunes.apple.com/us/album/the-album/id1234")
        self.assertEqual(info["media_type"], "album")
        self.assertEqual(info["media_id"], "1234")

    def test_parse_rejects_foreign_urls(self):
        self.assertIsNone(applemusic_backend.parse_apple_url(
            "https://example.com/album/1"))
        self.assertIsNone(applemusic_backend.parse_apple_url(""))

    def test_is_apple_music_url(self):
        self.assertTrue(applemusic_backend.is_apple_music_url(
            "https://geo.music.apple.com/us/album/x/1"))
        self.assertTrue(applemusic_backend.is_apple_music_url(
            "https://itunes.apple.com/us/album/x/id1"))
        self.assertFalse(applemusic_backend.is_apple_music_url(
            "https://example.com/x"))


class AppleMusicExtractTests(unittest.TestCase):
    def test_extract_song_looks_up_metadata(self):
        lookup = {"results": [_track(1, "One")]}
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json.return_value = lookup
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=response) as get:
            items, title = applemusic_backend.extract_flat(
                "https://music.apple.com/us/song/1")

        self.assertEqual(title, "One")
        self.assertEqual(items[0]["artist"], "Artist")
        self.assertEqual(items[0]["album"], "Album")
        self.assertEqual(items[0]["duration_s"], 180)
        self.assertEqual(get.call_args.args[0],
                         applemusic_backend._ITUNES_LOOKUP_URL)

    def test_extract_song_falls_back_to_placeholder(self):
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json.return_value = {"results": []}
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=response):
            items, _title = applemusic_backend.extract_flat(
                "https://music.apple.com/us/song/9")

        self.assertEqual(items[0]["url"], "https://music.apple.com/us/song/9")

    def test_extract_album_returns_track_list(self):
        results = [_track(1, "Album")] + [
            _track(10, "Ten", url="https://music.apple.com/us/album/a/1?i=10"),
            _track(11, "Eleven", url="https://music.apple.com/us/album/a/1?i=11"),
        ]
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json.return_value = {"results": results}
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=response):
            items, title = applemusic_backend.extract_flat(
                "https://music.apple.com/us/album/slug/99")

        self.assertEqual([item["title"] for item in items],
                         ["Ten", "Eleven"])
        self.assertEqual(title, "Album")

    def test_extract_playlist_uses_catalog_fallback(self):
        # iTunes lookup does not know playlist (pl.*) ids, so resolution
        # falls back to the catalog API with an anonymous token.
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json.return_value = {"results": []}
        fake_api = mock.Mock()
        fake_api.getplaylist.return_value = {
            "data": [{
                "attributes": {"name": "Mix"},
                "relationships": {"tracks": {"data": [
                    {"id": "100", "attributes": {
                        "name": "A", "albumName": "An album", "artistName": "X",
                        "durationInMillis": 200000}},
                    {"id": "101", "attributes": {"name": "B"}},
                ]}},
            }],
        }
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=response), \
             mock.patch.object(applemusic_backend, "_anonymous_api",
                               return_value=fake_api):
            items, title = applemusic_backend.extract_flat(
                "https://music.apple.com/us/playlist/pl.abc")

        self.assertEqual(title, "Mix")
        self.assertEqual([item["title"] for item in items], ["A", "B"])
        self.assertTrue(items[0]["url"].endswith("/song/100"))

    def test_extract_rejects_unsupported(self):
        with self.assertRaises(RuntimeError):
            applemusic_backend.extract_flat(
                "https://music.apple.com/us/artist/123")
        with self.assertRaises(RuntimeError):
            applemusic_backend.extract_flat("https://example.com/x")


class AppleMusicCookieTests(unittest.TestCase):
    def test_parse_netscape_cookies(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cookies.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(
                    "# Netscape HTTP Cookie File\n"
                    ".music.apple.com\tTRUE\t/\tTRUE\t0\tfoo\tbar\n"
                    "#HttpOnly_.music.apple.com\tTRUE\t/\tTRUE\t0\t"
                    "media-user-token\ttoken123\n"
                    "broken-line\n"
                )
            cookies = applemusic_backend._cookies_from_file(path)
        self.assertEqual(cookies,
                         {"foo": "bar", "media-user-token": "token123"})

    def test_download_without_cookies_uses_free_fallback(self):
        api = mock.Mock()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_anonymous_api",
                                   return_value=api) as anon, \
                 mock.patch.object(
                     applemusic_backend, "_catalog_song",
                     return_value={"data": [{"id": "1",
                                                "attributes": {"name": "One"}}]}), \
                 mock.patch.object(
                     applemusic_backend, "_download_free_song",
                     return_value="song.m4a") as free, \
                 mock.patch("blinddl.gamdl_backend.available",
                            return_value=False):
                result = applemusic_backend.download(
                    "https://music.apple.com/us/song/1", tmp, {})
        self.assertEqual(result, "song.m4a")
        anon.assert_called_once()
        free.assert_called_once()

    def test_free_mode_rejects_library_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("blinddl.gamdl_backend.available",
                            return_value=False):
                with self.assertRaisesRegex(RuntimeError,
                                            "library links need your Apple"):
                    applemusic_backend.download(
                        "https://music.apple.com/us/library-songs/456",
                        tmp, {})

    def test_download_requires_media_user_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cookies.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("a\tTRUE\t/\tTRUE\t0\tfoo\tbar\n")
            with self.assertRaises(RuntimeError) as ctx:
                applemusic_backend.download(
                    "https://music.apple.com/us/song/1", "out",
                    {"apple_music_cookies": path})
            self.assertIn("media-user-token", str(ctx.exception))


class AppleMusicDownloadTests(unittest.TestCase):
    def _fake_item(self):
        return SimpleNamespace(
            media_tags=SimpleNamespace(
                track=3, title="Three",
                asmp4tags=lambda: {"\xa9nam": ["Three"]}),
            cover_url="",
            lyrics=None,
            stream_info=SimpleNamespace(
                audio_track=SimpleNamespace(
                    stream_url="https://example.com/stream.m3u8")),
            decryption_key=SimpleNamespace(
                audio_track=SimpleNamespace(key="00" * 16)),
        )

    def _fake_ffmpeg(self, run):
        def _run(command, **kwargs):
            with open(command[-1], "wb") as handle:
                handle.write(b"fake-m4a")
            return SimpleNamespace(returncode=0, stderr="", stdout="")

        run.side_effect = _run

    @staticmethod
    def _fake_hls_download(self, filename, info_dict):
        with open(filename, "wb") as handle:
            handle.write(b"encrypted")
        return True, ""

    def _patch_download_tools(self, run):
        """Context stack for the two real-world calls a download makes."""
        self._fake_ffmpeg(run)
        return mock.patch(
            "yt_dlp.downloader.hls.HlsFD.download",
            autospec=True, side_effect=self._fake_hls_download)

    def test_download_prefers_current_gamdl_for_m4a(self):
        from blinddl import gamdl_backend

        with tempfile.TemporaryDirectory() as tmp:
            cookies = os.path.join(tmp, "cookies.txt")
            with open(cookies, "w", encoding="utf-8") as handle:
                handle.write(
                    "# Netscape HTTP Cookie File\n"
                    ".music.apple.com\tTRUE\t/\tTRUE\t0\tmedia-user-token\ttoken123\n"
                )

            with mock.patch.object(gamdl_backend, "available", return_value=True), \
                 mock.patch.object(gamdl_backend, "download",
                                   return_value=tmp) as gamdl_download, \
                 mock.patch.object(applemusic_backend, "_authenticated_api") as native:
                result = applemusic_backend.download(
                    "https://music.apple.com/us/song/1", tmp,
                    {"apple_music_cookies": cookies})

            self.assertEqual(result, tmp)
            gamdl_download.assert_called_once()
            native.assert_not_called()

    def test_download_song_uses_in_process_pipeline(self):
        api = mock.Mock()
        api.getsong.return_value = {
            "data": [{"id": "1", "attributes": {"name": "One"}}]
        }
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_authenticated_api",
                                   return_value=(api, None)), \
                 mock.patch("musicdl.modules.utils.appleutils."
                            "AppleMusicClientDownloadSongUtils.getdownloaditem",
                            return_value=self._fake_item()), \
                 mock.patch.object(applemusic_backend.subprocess, "run") as run, \
                 self._patch_download_tools(run):
                applemusic_backend.download(
                    "https://music.apple.com/us/song/1", tmp,
                    {"apple_music_cookies": "/x"})
            self.assertTrue(os.path.isfile(os.path.join(tmp, "03 One.m4a")))
            self.assertIn("-decryption_key", run.call_args.args[0])
            self.assertIn("ffmpeg", run.call_args.args[0])

    def test_download_song_mp3_v0_converts(self):
        api = mock.Mock()
        api.getsong.return_value = {
            "data": [{"id": "1", "attributes": {"name": "One"}}]
        }
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_authenticated_api",
                                   return_value=(api, None)), \
                 mock.patch("musicdl.modules.utils.appleutils."
                            "AppleMusicClientDownloadSongUtils.getdownloaditem",
                            return_value=self._fake_item()), \
                 mock.patch.object(applemusic_backend.subprocess, "run") as run, \
                 self._patch_download_tools(run):
                applemusic_backend.download(
                    "https://music.apple.com/us/song/1", tmp,
                    {"apple_music_cookies": "/x",
                     "apple_music_format": "mp3_v0"})
            self.assertTrue(os.path.isfile(os.path.join(tmp, "03 One.mp3")))
            self.assertFalse(os.path.isfile(os.path.join(tmp, "03 One.m4a")))
            mp3_command = run.call_args_list[-1].args[0]
            self.assertTrue(mp3_command[-1].endswith(".mp3"))
            self.assertIn("libmp3lame", mp3_command)
            self.assertIn("-q:a", mp3_command)
            self.assertEqual(len(run.call_args_list), 2)

    def test_download_song_keeps_m4a_by_default(self):
        api = mock.Mock()
        api.getsong.return_value = {
            "data": [{"id": "1", "attributes": {"name": "One"}}]
        }
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_authenticated_api",
                                   return_value=(api, None)), \
                 mock.patch("musicdl.modules.utils.appleutils."
                            "AppleMusicClientDownloadSongUtils.getdownloaditem",
                            return_value=self._fake_item()), \
                 mock.patch.object(applemusic_backend.subprocess, "run") as run, \
                 self._patch_download_tools(run):
                applemusic_backend.download(
                    "https://music.apple.com/us/song/1", tmp,
                    {"apple_music_cookies": "/x"})
            self.assertTrue(os.path.isfile(os.path.join(tmp, "03 One.m4a")))
            self.assertEqual(len(run.call_args_list), 1)

    def test_download_album_writes_subfolder(self):
        api = mock.Mock()
        api.client.get.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": [{
                "attributes": {"name": "Album"},
                "relationships": {"tracks": {"data": [
                    {"id": "1", "attributes": {"playParams": {"catalogId": "1"}}},
                    {"id": "2", "attributes": {"playParams": {"catalogId": "2"}}},
                ]}},
            }]},
        )
        api.getsong.side_effect = [
            {"data": [{"id": "1", "attributes": {"name": "One"}}]},
            {"data": [{"id": "2", "attributes": {"name": "Two"}}]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_authenticated_api",
                                   return_value=(api, None)), \
                 mock.patch("musicdl.modules.utils.appleutils."
                            "AppleMusicClientDownloadSongUtils.getdownloaditem",
                            side_effect=[self._fake_item(),
                                         self._fake_item()]), \
                 mock.patch.object(applemusic_backend.subprocess, "run") as run, \
                 self._patch_download_tools(run):
                applemusic_backend.download(
                    "https://music.apple.com/us/album/x/9", tmp,
                    {"apple_music_cookies": "/x"})
            subfolder = os.path.join(tmp, "Album")
            self.assertTrue(
                os.path.isfile(os.path.join(subfolder, "03 One.m4a")))
            self.assertTrue(
                os.path.isfile(os.path.join(subfolder, "03 Two.m4a")))
            self.assertEqual(len(run.call_args_list), 2)

    def test_download_album_skips_idless_and_disambiguates_same_titles(self):
        api = mock.Mock()
        api.client.get.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": [{
                "attributes": {"name": "Album"},
                "relationships": {"tracks": {"data": [
                    {"attributes": {}},
                    {"id": "1", "attributes": {"playParams": {"catalogId": "1"}}},
                    {"id": "2", "attributes": {"playParams": {"catalogId": "2"}}},
                ]}},
            }]},
        )
        api.getsong.side_effect = [
            {"data": [{"id": "1", "attributes": {"name": "Same"}}]},
            {"data": [{"id": "2", "attributes": {"name": "Same"}}]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_authenticated_api",
                                   return_value=(api, None)), \
                 mock.patch("musicdl.modules.utils.appleutils."
                            "AppleMusicClientDownloadSongUtils.getdownloaditem",
                            side_effect=[self._fake_item(),
                                         self._fake_item()]), \
                 mock.patch.object(applemusic_backend.subprocess, "run") as run, \
                 self._patch_download_tools(run):
                applemusic_backend.download(
                    "https://music.apple.com/us/album/x/9", tmp,
                    {"apple_music_cookies": "/x"})
            subfolder = os.path.join(tmp, "Album")
            self.assertEqual(api.getsong.call_count, 2)
            self.assertTrue(os.path.isfile(
                os.path.join(subfolder, "03 Same.m4a")))
            self.assertTrue(os.path.isfile(
                os.path.join(subfolder, "03 Same (2).m4a")))

    def test_download_album_without_tracks_errors(self):
        api = mock.Mock()
        api.client.get.return_value = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": [{"attributes": {"name": "Empty"}}]},
        )
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_authenticated_api",
                                   return_value=(api, None)):
                with self.assertRaises(RuntimeError):
                    applemusic_backend.download(
                        "https://music.apple.com/us/album/x/9", tmp,
                        {"apple_music_cookies": "/x"})


class AppleMusicRegressionTests(unittest.TestCase):
    def test_safe_name_dotdot_cannot_traverse(self):
        self.assertEqual(applemusic_backend._safe_name(".."), "Unknown")
        self.assertEqual(applemusic_backend._safe_name("."), "Unknown")

    def test_evil_hosts_are_not_apple_music(self):
        self.assertFalse(applemusic_backend.is_apple_music_url(
            "https://evil.example/music.apple.com/us/song/x/1"))
        self.assertFalse(applemusic_backend.is_apple_music_url(
            "https://notmusic.apple.com/us/song/123"))
        self.assertIsNone(applemusic_backend.parse_apple_url(
            "https://notmusic.apple.com/us/song/123"))
        self.assertTrue(applemusic_backend.is_apple_music_url(
            "https://music.apple.com/us/song/123"))

    def test_unique_out_path_disambiguates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "Song.m4a")
            with open(path, "wb") as fh:
                fh.write(b"x")
            self.assertTrue(applemusic_backend._unique_out_path(path)
                            .endswith("Song (2).m4a"))


class AppleMusicBrowseTests(unittest.TestCase):
    """Opening the album or the artist a search result names."""

    def test_a_search_result_carries_the_ids_that_open_it(self):
        results = {"results": [{
            "trackName": "One More Time",
            "artistName": "Daft Punk",
            "collectionName": "Discovery",
            "trackViewUrl": "https://music.apple.com/us/album/x/1?i=2",
            "collectionId": 1,
            "artistId": 5,
            "trackTimeMillis": 320000,
        }]}
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=_response(results)):
            items = applemusic_backend.search("one more time")

        self.assertEqual(items[0]["album_id"], "1")
        self.assertEqual(items[0]["artist_id"], "5")

    def test_a_track_the_catalog_api_built_cannot_be_browsed_from(self):
        # The catalog API's track records carry neither id, so those rows
        # arrive with "" and are simply not offered the two commands.
        item = applemusic_backend._track_item({"trackName": "Solo"}, "url")
        self.assertEqual(item["album_id"], "")
        self.assertEqual(item["artist_id"], "")

    def test_browsing_an_album_lists_its_tracks_in_running_order(self):
        results = {"results": [
            {"collectionName": "Discovery", "collectionId": 1,
             "artistId": 5, "wrapperType": "collection"},
            {"trackName": "One More Time", "artistName": "Daft Punk",
             "collectionId": 1, "artistId": 5,
             "trackViewUrl": "https://music.apple.com/us/album/x/1?i=2"},
            {"trackName": "Aerodynamic", "artistName": "Daft Punk",
             "collectionId": 1, "artistId": 5,
             "trackViewUrl": "https://music.apple.com/us/album/x/1?i=3"},
        ]}
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=_response(results)) as get:
            items, title = applemusic_backend.album_items(1)

        self.assertEqual(get.call_args.kwargs["params"]["id"], "1")
        self.assertEqual(title, "Discovery")
        self.assertEqual([item["title"] for item in items],
                         ["One More Time", "Aerodynamic"])
        self.assertEqual({item["album"] for item in items}, {"Discovery"})

    def test_an_album_id_itunes_does_not_know_lists_nothing(self):
        # A playlist's pl.* id reaches lookup and comes back with the query
        # echoed and no results. That is "nothing to list", not a failure.
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=_response({"results": []})):
            items, title = applemusic_backend.album_items("pl.abc")

        self.assertEqual(items, [])
        self.assertEqual(title, "")

    def test_browsing_an_artist_lists_every_release_they_have_out(self):
        results = {"results": [
            {"wrapperType": "artist", "artistId": 5, "artistName": "Daft Punk"},
            {"collectionId": 1, "collectionName": "Discovery", "trackCount": 14,
             "artistId": 5, "artistName": "Daft Punk",
             "collectionViewUrl": "https://music.apple.com/us/album/1"},
            {"collectionId": 2, "collectionName": "Homework", "trackCount": 16,
             "artistId": 5, "artistName": "Daft Punk",
             "collectionViewUrl": "https://music.apple.com/us/album/2"},
        ]}
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=_response(results)) as get:
            items, name = applemusic_backend.artist_albums(5)

        self.assertEqual(get.call_args.kwargs["params"]["entity"], "album")
        self.assertEqual(name, "Daft Punk")
        # The artist record itself is first and has no release to open, so
        # it names the page rather than becoming a row on it.
        self.assertEqual([item["title"] for item in items],
                         ["Discovery", "Homework"])
        self.assertEqual([item["kind"] for item in items],
                         ["applemusic_album", "applemusic_album"])
        self.assertEqual({item["artist_id"] for item in items}, {"5"})
        self.assertEqual(items[0]["format"], "Album, 14 tracks")

    def test_browsing_without_an_id_says_so_rather_than_asking(self):
        with mock.patch.object(applemusic_backend.requests, "get") as get:
            with self.assertRaises(RuntimeError):
                applemusic_backend.artist_albums("")
            with self.assertRaises(RuntimeError):
                applemusic_backend.album_items(None)
        get.assert_not_called()


class AppleMusicFixTests(unittest.TestCase):
    def test_parse_countryless_url_has_default_storefront(self):
        info = applemusic_backend.parse_apple_url(
            "https://music.apple.com/album/x/123")
        self.assertEqual(info["storefront"], "us")
        self.assertEqual(info["media_id"], "123")
        self.assertFalse(info["library"])
        self.assertEqual(
            applemusic_backend._storefront_for(
                info, {"apple_music_storefront": "gb"}), "gb")
        explicit = applemusic_backend.parse_apple_url(
            "https://music.apple.com/ca/album/x/123")
        self.assertEqual(
            applemusic_backend._storefront_for(
                explicit, {"apple_music_storefront": "gb"}), "ca")

    def test_parse_beta_and_classical_hosts(self):
        for host in ("beta.music.apple.com", "classical.music.apple.com"):
            url = f"https://{host}/us/album/x/1440915329"
            self.assertTrue(applemusic_backend.is_apple_music_url(url))
            self.assertEqual(
                applemusic_backend.parse_apple_url(url)["media_id"],
                "1440915329")

    def test_parse_library_urls_mark_library(self):
        playlist = applemusic_backend.parse_apple_url(
            "https://music.apple.com/us/library/playlist/pl.u-123")
        self.assertEqual(playlist["media_type"], "playlist")
        self.assertEqual(playlist["media_id"], "pl.u-123")
        self.assertEqual(playlist["storefront"], "us")
        self.assertTrue(playlist["library"])
        song = applemusic_backend.parse_apple_url(
            "https://music.apple.com/gb/library-songs/456")
        self.assertEqual(song["media_type"], "song")
        self.assertEqual(song["media_id"], "456")
        self.assertEqual(song["storefront"], "gb")
        self.assertTrue(song["library"])
        self.assertTrue(applemusic_backend.is_apple_music_url(
            "https://music.apple.com/us/library/songs/456"))

    def test_parse_strips_id_prefix_on_music_host(self):
        info = applemusic_backend.parse_apple_url(
            "https://music.apple.com/us/album/x/id123")
        self.assertEqual(info["media_id"], "123")

    def test_parse_library_item_ids_with_single_letter_prefix(self):
        for path, media_type, media_id in (
            ("song/i.123abc", "song", "i.123abc"),
            ("album/l.456def", "album", "l.456def"),
            ("playlist/p.789", "playlist", "p.789"),
        ):
            info = applemusic_backend.parse_apple_url(
                f"https://music.apple.com/us/library/{path}")
            self.assertEqual(info["media_type"], media_type)
            self.assertEqual(info["media_id"], media_id)
            self.assertTrue(info["library"])

    def test_parse_ignores_a_malformed_song_subid(self):
        info = applemusic_backend.parse_apple_url(
            "https://music.apple.com/us/album/x/123?i=not-an-id")
        self.assertIsNone(info["sub_id"])
        valid = applemusic_backend.parse_apple_url(
            "https://music.apple.com/us/album/x/123?i=456")
        self.assertEqual(valid["sub_id"], "456")

    def test_search_uses_configured_storefront(self):
        with mock.patch.object(applemusic_backend.requests, "get",
                               return_value=_response({"results": []})) as get:
            applemusic_backend.search(
                "query", config={"apple_music_storefront": "GB"})
        self.assertEqual(get.call_args.kwargs["params"]["country"], "gb")

    def test_playlist_item_sizes_artwork_and_keeps_storefront(self):
        item = applemusic_backend._catalog_playlist_item({
            "id": "pl.1",
            "attributes": {
                "name": "Mix",
                "artwork": {"url": "https://is1-ssl.mzstatic.com/x/{w}x{h}bb.jpg"},
            },
        }, "gb")
        self.assertEqual(item["url"],
                         "https://music.apple.com/gb/playlist/pl.1")
        self.assertEqual(item["artwork_url"],
                         "https://is1-ssl.mzstatic.com/x/600x600bb.jpg")

    def test_collection_pagination_follows_next_links(self):
        api = mock.Mock()
        api.getextendedapidata.return_value = {"data": [{"id": "3"}]}
        collection = {"relationships": {"tracks": {
            "data": [{"id": "1"}, {"id": "2"}],
            "next": "/v1/catalog/us/playlists/pl.x/tracks?offset=2",
        }}}
        result = applemusic_backend._complete_collection_tracks(api, collection)
        self.assertEqual([track["id"] for track in
                          applemusic_backend._relationships_tracks(result)],
                         ["1", "2", "3"])
        api.getextendedapidata.assert_called_once()

    def test_catalog_song_falls_back_to_another_storefront_on_404(self):
        import requests

        api = mock.Mock()
        api.storefront = "jp"
        error = requests.HTTPError("404")
        error.response = SimpleNamespace(status_code=404)

        def getsong(song_id):
            if api.storefront == "jp":
                raise error
            return {"data": [{"id": song_id,
                              "attributes": {"name": "Song"}}]}

        api.getsong.side_effect = getsong
        song = applemusic_backend._catalog_song(
            api, "1", storefronts=["jp", "us"])
        self.assertEqual(song["id"], "1")
        self.assertEqual(api.storefront, "us")

    def test_catalog_album_falls_back_to_another_storefront_on_404(self):
        import requests

        api = mock.Mock()
        api.storefront = "jp"
        api.language = "en-US"
        error = requests.HTTPError("404")
        error.response = SimpleNamespace(status_code=404)

        def get(url, params=None):
            response = mock.Mock()
            if "/jp/" in url:
                response.raise_for_status.side_effect = error
            else:
                response.raise_for_status = mock.Mock()
                response.json.return_value = {"data": [{
                    "id": "9",
                    "attributes": {"name": "Album"},
                    "relationships": {"tracks": {"data": []}},
                }]}
            return response

        api.client.get.side_effect = get
        album = applemusic_backend._catalog_album(
            api, "9", storefronts=["jp", "us"])
        self.assertEqual(album["id"], "9")
        self.assertEqual(api.storefront, "us")

    def test_free_m4a_tags_store_isrc(self):
        tags = mock.MagicMock()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "song.m4a")
            with open(path, "wb") as handle:
                handle.write(b"m4a")
            with mock.patch("mutagen.mp4.MP4", return_value=tags), \
                 mock.patch("mutagen.mp4.MP4FreeForm",
                            side_effect=lambda data: data), \
                 mock.patch.object(applemusic_backend,
                                   "_free_cover_bytes", return_value=None):
                applemusic_backend._write_free_tags(
                    path, {"name": "Song", "isrc": "USABC1234567"})
        tags.__setitem__.assert_any_call(
            "----:com.apple.iTunes:ISRC", [b"USABC1234567"])

    def test_native_m4a_tags_store_isrc(self):
        item = SimpleNamespace(media_tags=None, cover_url="", lyrics=None)
        tags = mock.MagicMock()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "song.m4a")
            with open(path, "wb") as handle:
                handle.write(b"m4a")
            with mock.patch("mutagen.mp4.MP4", return_value=tags), \
                 mock.patch("mutagen.mp4.MP4FreeForm",
                            side_effect=lambda data: data):
                applemusic_backend._write_tags(
                    path, item, "USABC1234567")
        tags.__setitem__.assert_any_call(
            "----:com.apple.iTunes:ISRC", [b"USABC1234567"])

    def test_catalog_album_paginates_track_relationship(self):
        api = mock.Mock()
        api.storefront = "gb"
        api.language = "en-US"
        api.client.get.return_value = _response({"data": [{
            "id": "1",
            "attributes": {"name": "Album"},
            "relationships": {"tracks": {
                "data": [{"id": "10"}],
                "next": "/v1/catalog/gb/albums/1/tracks?offset=1",
            }},
        }]})
        api.getextendedapidata.return_value = {"data": [{"id": "11"}]}
        collection = applemusic_backend._catalog_album(api, "1")
        self.assertEqual(
            [track["id"] for track in
             applemusic_backend._relationships_tracks(collection)],
            ["10", "11"])

    def test_library_playlist_items_use_catalog_ids(self):
        resource = {
            "attributes": {"name": "Library Mix"},
            "relationships": {"tracks": {"data": [
                {"id": "lib1", "attributes": {
                    "name": "Song", "artistName": "Artist",
                    "playParams": {"catalogId": "55"},
                    "artwork": {"url":
                                "https://is1-ssl.mzstatic.com/x/{w}x{h}bb.jpg"},
                }},
                {"id": "lib2", "attributes": {"name": "Local Only"}},
            ]}},
        }
        api = mock.Mock()
        api.storefront = "gb"
        api.language = "en-US"
        api.client.get.return_value = _response({"data": [resource]})
        with mock.patch.object(applemusic_backend, "_authenticated_api",
                               return_value=(api, None)):
            items = applemusic_backend._library_collection_items(
                {"media_type": "playlist", "media_id": "pl.u-1",
                 "storefront": "gb", "library": True}, {})
        self.assertEqual([item["title"] for item in items], ["Song"])
        self.assertEqual(items[0]["url"],
                         "https://music.apple.com/gb/song/55")
        self.assertEqual(items[0]["artwork_url"],
                         "https://is1-ssl.mzstatic.com/x/600x600bb.jpg")
        call = api.client.get.call_args
        self.assertTrue(call.args[0].endswith(
            "/v1/me/library/playlists/pl.u-1"))
        self.assertEqual(call.kwargs["params"]["include"], "catalog,tracks")

    def test_album_download_continues_after_a_failed_track(self):
        api = mock.Mock()
        api.client.get.return_value = _response({"data": [{
            "attributes": {"name": "Album"},
            "relationships": {"tracks": {"data": [
                {"id": "1", "attributes": {"playParams": {"catalogId": "1"}}},
                {"id": "2", "attributes": {"playParams": {"catalogId": "2"}}},
            ]}},
        }]})
        progress = []
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_authenticated_api",
                                   return_value=(api, None)), \
                 mock.patch.object(applemusic_backend, "_catalog_song",
                                   side_effect=[{"id": "1"}, {"id": "2"}]), \
                 mock.patch.object(applemusic_backend, "_download_song",
                                   side_effect=[RuntimeError("bad track"), "ok"]):
                result = applemusic_backend.download(
                    "https://music.apple.com/us/album/x/9", tmp,
                    {"apple_music_cookies": "/x"},
                    progress_cb=lambda done, total: progress.append(
                        (done, total)))
        self.assertEqual(result, os.path.join(tmp, "Album"))
        self.assertEqual(progress, [(1, 2), (2, 2)])

    def test_album_download_fails_when_every_track_fails(self):
        api = mock.Mock()
        api.client.get.return_value = _response({"data": [{
            "attributes": {"name": "Album"},
            "relationships": {"tracks": {"data": [
                {"id": "1", "attributes": {"playParams": {"catalogId": "1"}}},
            ]}},
        }]})
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_authenticated_api",
                                   return_value=(api, None)), \
                 mock.patch.object(applemusic_backend, "_catalog_song",
                                   return_value={"id": "1"}), \
                 mock.patch.object(applemusic_backend, "_download_song",
                                   side_effect=RuntimeError("broken")):
                with self.assertRaisesRegex(RuntimeError,
                                            "Could not download any track"):
                    applemusic_backend.download(
                        "https://music.apple.com/us/album/x/9", tmp,
                        {"apple_music_cookies": "/x"})

    def test_single_download_reports_progress(self):
        api = mock.Mock()
        api.getsong.return_value = {"data": [{"id": "1"}]}
        progress = []
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_authenticated_api",
                                   return_value=(api, None)), \
                 mock.patch.object(applemusic_backend, "_download_song",
                                   return_value="song.m4a"):
                result = applemusic_backend.download(
                    "https://music.apple.com/us/song/1", tmp,
                    {"apple_music_cookies": "/x"},
                    progress_cb=lambda done, total: progress.append(
                        (done, total)))
        self.assertEqual(result, "song.m4a")
        self.assertEqual(progress, [(0, 1), (1, 1)])

    def test_modern_codec_falls_back_to_legacy_aac(self):
        from musicdl.modules.utils import appleutils

        modern = SimpleNamespace(
            media_tags=None, cover_url="", lyrics=None,
            stream_info=None, decryption_key=None)
        legacy = SimpleNamespace(
            media_tags=SimpleNamespace(
                track=1, title="One", asmp4tags=lambda: {}),
            cover_url="", lyrics=None,
            stream_info=SimpleNamespace(
                audio_track=SimpleNamespace(
                    stream_url="https://example.test/legacy.m3u8")),
            decryption_key=SimpleNamespace(
                audio_track=SimpleNamespace(key="11" * 16)),
        )
        codecs = []

        def fake_getdownloaditem(**kwargs):
            codecs.append(kwargs["codec"])
            return modern if len(codecs) == 1 else legacy

        def fake_stream(stream_url, key, path, cancel_event=None,
                        decryption_kid=None):
            with open(path, "wb") as handle:
                handle.write(b"audio")

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch(
                "musicdl.modules.utils.appleutils."
                "AppleMusicClientDownloadSongUtils.getdownloaditem",
                side_effect=fake_getdownloaditem,
            ), mock.patch.object(applemusic_backend, "_download_stream",
                                 side_effect=fake_stream), \
                 mock.patch.object(applemusic_backend, "_write_tags"):
                out = applemusic_backend._download_song(
                    mock.Mock(), None, {"attributes": {"name": "One"}},
                    None, tmp, audio_format="m4a")
            self.assertEqual(codecs,
                             [appleutils.SongCodec.AAC,
                              appleutils.SongCodec.AAC_LEGACY])
            self.assertTrue(out.endswith("01 One.m4a"))
            self.assertTrue(os.path.isfile(out))

    def test_modern_stream_uses_kid_key_dictionary(self):
        def fake_hls(self, filename, info_dict):
            with open(filename, "wb") as handle:
                handle.write(b"encrypted")
            return True, ""

        def fake_ffmpeg(command, **kwargs):
            with open(command[-1], "wb") as handle:
                handle.write(b"decoded")
            return SimpleNamespace(returncode=0, stderr="", stdout="")

        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "song.m4a")
            with mock.patch(
                "yt_dlp.downloader.hls.HlsFD.download", autospec=True,
                side_effect=fake_hls,
            ), mock.patch.object(applemusic_backend.subprocess, "run",
                                 side_effect=fake_ffmpeg) as run:
                applemusic_backend._download_stream(
                    "https://example.test/s.m3u8", "11" * 16, out,
                    decryption_kid="22" * 16)
            command = run.call_args.args[0]
            self.assertIn("-decryption_keys", command)
            self.assertIn(f"{'22' * 16}={'11' * 16}", command)
            self.assertTrue(os.path.isfile(out))


class AppleMusicFreeDownloadTests(unittest.TestCase):
    def _attrs(self):
        return {
            "name": "Three", "trackNumber": 3, "isrc": "USX123456789",
            "artistName": "Artist", "durationInMillis": 180000,
        }

    def test_free_song_prefers_tidal_and_downloads_requested_format(self):
        attrs = self._attrs()

        def fake_tidal(isrc, tmp_dir, cancel_event):
            path = os.path.join(tmp_dir, "source.flac")
            with open(path, "wb") as handle:
                handle.write(b"flac")
            return path

        def fake_convert(source, out_path, audio_format):
            with open(out_path, "wb") as handle:
                handle.write(b"m4a")

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_tidal_free_source",
                                   side_effect=fake_tidal) as tidal, \
                 mock.patch.object(applemusic_backend, "_convert_free_audio",
                                   side_effect=fake_convert), \
                 mock.patch.object(applemusic_backend, "_write_free_tags") as tags:
                result = applemusic_backend._download_free_song(
                    {"attributes": attrs}, tmp, "m4a")
                self.assertEqual(os.path.basename(result), "03 Three.m4a")
                self.assertTrue(os.path.isfile(result))
            self.assertEqual(tidal.call_args.args[0], "USX123456789")
            tags.assert_called_once_with(result, attrs)

    def test_free_song_uses_flacmusic_before_youtube(self):
        attrs = self._attrs()

        def fake_flacmusic(attrs_arg, tmp_dir, cancel_event):
            path = os.path.join(tmp_dir, "flacmusic.flac")
            with open(path, "wb") as handle:
                handle.write(b"fLaC")
            return path

        def fake_convert(source, out_path, audio_format):
            with open(out_path, "wb") as handle:
                handle.write(b"m4a")

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_tidal_free_source",
                                   side_effect=RuntimeError("not on TIDAL")), \
                 mock.patch.object(applemusic_backend, "_flacmusic_free_source",
                                   side_effect=fake_flacmusic) as flacmusic, \
                 mock.patch.object(applemusic_backend, "_youtube_free_source") \
                 as youtube, \
                 mock.patch.object(applemusic_backend, "_convert_free_audio",
                                   side_effect=fake_convert), \
                 mock.patch.object(applemusic_backend, "_write_free_tags"):
                result = applemusic_backend._download_free_song(
                    {"attributes": attrs}, tmp, "m4a")
            self.assertTrue(result.endswith("03 Three.m4a"))
            flacmusic.assert_called_once()
            youtube.assert_not_called()

    def test_free_song_falls_back_to_youtube_when_tidal_and_flacmusic_fail(self):
        attrs = self._attrs()

        def fake_youtube(attrs_arg, tmp_dir, cancel_event, config):
            path = os.path.join(tmp_dir, "youtube.webm")
            with open(path, "wb") as handle:
                handle.write(b"opus")
            return path

        def fake_convert(source, out_path, audio_format):
            with open(out_path, "wb") as handle:
                handle.write(b"mp3")

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_tidal_free_source",
                                   side_effect=RuntimeError("not on TIDAL")), \
                 mock.patch.object(applemusic_backend, "_flacmusic_free_source",
                                   side_effect=RuntimeError("not on FlacMusic")), \
                 mock.patch.object(applemusic_backend, "_youtube_free_source",
                                   side_effect=fake_youtube) as youtube, \
                 mock.patch.object(applemusic_backend, "_convert_free_audio",
                                   side_effect=fake_convert), \
                 mock.patch.object(applemusic_backend, "_write_free_tags"):
                result = applemusic_backend._download_free_song(
                    {"attributes": attrs}, tmp, "mp3_320")
            self.assertTrue(result.endswith("03 Three.mp3"))
            youtube.assert_called_once()

    def test_free_song_reports_all_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_tidal_free_source",
                                   side_effect=RuntimeError("not on TIDAL")), \
                 mock.patch.object(applemusic_backend, "_flacmusic_free_source",
                                   side_effect=RuntimeError("not on FlacMusic")), \
                 mock.patch.object(applemusic_backend, "_youtube_free_source",
                                   side_effect=RuntimeError("no match")):
                with self.assertRaisesRegex(
                        RuntimeError,
                        "TIDAL: not on TIDAL; FlacMusic: not on FlacMusic; "
                        "YouTube Music: no match"):
                    applemusic_backend._download_free_song(
                        {"attributes": self._attrs()}, tmp, "m4a")

    def test_free_conversion_uses_the_requested_apple_format(self):
        with mock.patch.object(applemusic_backend, "_run_ffmpeg") as run:
            applemusic_backend._convert_free_audio(
                "in.flac", "out.m4a", "alac")
            alac = run.call_args.args[0]
            self.assertIn("alac", alac)
            self.assertIn("out.m4a", alac)
            applemusic_backend._convert_free_audio(
                "in.flac", "out.m4a", "m4a")
            m4a = run.call_args.args[0]
            self.assertIn("aac", m4a)
            self.assertIn("256k", m4a)
            applemusic_backend._convert_free_audio(
                "in.flac", "out.mp3", "mp3_v0")
            mp3 = run.call_args.args[0]
            self.assertIn("libmp3lame", mp3)
            self.assertIn("-q:a", mp3)

    def test_free_album_download_uses_anonymous_api_and_subfolder(self):
        api = mock.Mock()
        api.client.get.return_value = _response({"data": [{
            "attributes": {"name": "Album"},
            "relationships": {"tracks": {"data": [
                {"id": "1", "attributes": {"playParams": {"catalogId": "1"}}},
                {"id": "2", "attributes": {"playParams": {"catalogId": "2"}}},
            ]}},
        }]})
        progress = []
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_anonymous_api",
                                   return_value=api), \
                 mock.patch.object(applemusic_backend, "_catalog_song",
                                   side_effect=[{"attributes": {"name": "One"}},
                                                {"attributes": {"name": "Two"}}]), \
                 mock.patch.object(applemusic_backend, "_download_free_song",
                                   side_effect=[RuntimeError("bad track"),
                                                "ok"]) as free, \
                 mock.patch("blinddl.gamdl_backend.available",
                            return_value=False), \
                 mock.patch.object(applemusic_backend, "_authenticated_api") \
                 as authenticated:
                result = applemusic_backend.download(
                    "https://music.apple.com/us/album/x/9", tmp, {},
                    progress_cb=lambda done, total: progress.append(
                        (done, total)))
        self.assertEqual(result, os.path.join(tmp, "Album"))
        self.assertEqual(progress, [(1, 2), (2, 2)])
        self.assertEqual(free.call_count, 2)
        authenticated.assert_not_called()

    def test_best_youtube_match_picks_closest_duration(self):
        items = [
            {"url": "https://youtu.be/live", "duration": 3600},
            {"url": "https://youtu.be/song", "duration": 201},
            {"url": "https://youtu.be/short", "duration": 30},
            {"url": "https://youtu.be/unknown"},
        ]
        chosen = applemusic_backend._best_youtube_match(items, 200)
        self.assertEqual(chosen["url"], "https://youtu.be/song")

    def test_youtube_ranking_skips_far_duration_results(self):
        items = [
            {"url": "https://youtu.be/album", "duration": 3600},
            {"url": "https://youtu.be/song", "duration": 89},
        ]
        ranked = applemusic_backend._rank_youtube_matches(items, 89)
        self.assertEqual([item["url"] for item in ranked],
                         ["https://youtu.be/song"])

    def test_youtube_fallback_tries_the_next_result_when_one_fails(self):
        attrs = self._attrs()

        def fake_extract(_query, **_kwargs):
            return [
                {"url": "https://youtu.be/blocked", "duration": 180},
                {"url": "https://youtu.be/works", "duration": 179},
            ], ""

        def fake_download(url, tmp_dir, **_kwargs):
            if url.endswith("blocked"):
                raise RuntimeError("403 Forbidden")
            path = os.path.join(tmp_dir, "works.webm")
            with open(path, "wb") as handle:
                handle.write(b"opus")
            return path

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend.ytdlp_backend,
                                   "extract_flat", side_effect=fake_extract), \
                 mock.patch.object(applemusic_backend.ytdlp_backend,
                                   "download", side_effect=fake_download) as dl:
                path = applemusic_backend._youtube_free_source(
                    attrs, tmp, None)
            self.assertTrue(path.endswith("works.webm"))
            self.assertEqual(dl.call_count, 2)

    def test_tidal_manifest_retries_a_transient_failure(self):
        with mock.patch.object(
                applemusic_backend.tidal_backend, "manifest_url",
                side_effect=[RuntimeError("429"), "https://example.test/a.mpd"]
        ) as manifest, mock.patch.object(applemusic_backend.time, "sleep"):
            url = applemusic_backend._tidal_manifest(5)
        self.assertEqual(url, "https://example.test/a.mpd")
        self.assertEqual(manifest.call_count, 2)

    def test_tidal_manifest_stops_on_a_server_error(self):
        with mock.patch.object(
                applemusic_backend.tidal_backend, "manifest_url",
                side_effect=RuntimeError("500 Server Error")
        ) as manifest, mock.patch.object(applemusic_backend.time, "sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "500"):
                applemusic_backend._tidal_manifest(5)
        self.assertEqual(manifest.call_count, 1)
        sleep.assert_not_called()

    def test_free_song_reports_stage_and_progress(self):
        attrs = self._attrs()

        def fake_tidal(isrc, tmp_dir, cancel_event, progress_cb=None):
            raise RuntimeError("not on TIDAL")

        def fake_flacmusic(attrs_arg, tmp_dir, cancel_event, progress_cb=None):
            if progress_cb is not None:
                progress_cb(50, 100)
            path = os.path.join(tmp_dir, "flacmusic.flac")
            with open(path, "wb") as handle:
                handle.write(b"fLaC")
            return path

        def fake_convert(source, out_path, audio_format):
            with open(out_path, "wb") as handle:
                handle.write(b"m4a")

        stages = []
        progress = []
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(applemusic_backend, "_tidal_free_source",
                                   side_effect=fake_tidal), \
                 mock.patch.object(applemusic_backend, "_flacmusic_free_source",
                                   side_effect=fake_flacmusic), \
                 mock.patch.object(applemusic_backend, "_convert_free_audio",
                                   side_effect=fake_convert), \
                 mock.patch.object(applemusic_backend, "_write_free_tags"):
                result = applemusic_backend._download_free_song(
                    {"attributes": attrs}, tmp, "m4a",
                    progress_cb=lambda done, total: progress.append((done, total)),
                    status_cb=stages.append)
        self.assertTrue(result.endswith("03 Three.m4a"))
        self.assertEqual(stages, [
            "Checking TIDAL...", "Checking FlacMusic...",
            "Converting audio...", "Writing tags...",
        ])
        self.assertEqual(progress[0], (0.05, 1.0))
        self.assertEqual(progress[-1], (0.95, 1.0))
        self.assertTrue(any(abs(done - 0.43) < 1e-9 and total == 1.0
                            for done, total in progress))


if __name__ == "__main__":
    unittest.main()

# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Apple Music client token, refresh, and retry behaviour."""

import base64
import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from musicdl.modules.utils import appleutils


def _token(expires_at, label="token"):
    def encode(payload):
        data = base64.urlsafe_b64encode(
            json.dumps(payload).encode("utf-8")).decode("ascii")
        return data.rstrip("=")

    return (f"{encode({'alg': 'none'})}."
            f"{encode({'exp': expires_at, 'label': label})}.sig")


def _response(text):
    return SimpleNamespace(
        text=text, status_code=200, raise_for_status=lambda: None)


class AppleUtilsTokenTests(unittest.TestCase):
    def setUp(self):
        self._saved_cache = dict(appleutils._DEVELOPER_TOKEN_CACHE)
        appleutils._DEVELOPER_TOKEN_CACHE.update(
            {"token": None, "expires_at": 0.0})

    def tearDown(self):
        appleutils._DEVELOPER_TOKEN_CACHE.clear()
        appleutils._DEVELOPER_TOKEN_CACHE.update(self._saved_cache)

    def test_selects_freshest_developer_token(self):
        old = _token(time.time() + 2 * 86400, "old")
        new = _token(time.time() + 9 * 86400, "new")
        self.assertEqual(
            appleutils._select_developer_token(f'"{old}" "{new}"'), new)

    def test_token_expiry_respects_refresh_margin(self):
        now = time.time()
        self.assertFalse(appleutils._developer_token_is_usable(
            _token(now - 10)))
        self.assertFalse(appleutils._developer_token_is_usable(
            _token(now + 3600)))
        self.assertTrue(appleutils._developer_token_is_usable(
            _token(now + 3 * 86400)))

    def test_gettoken_caches_and_force_refreshes(self):
        api = appleutils.AppleMusicClientAPIUtils(
            storefront="us", language="en-US")
        api.initializeclient()
        old = _token(time.time() + 7 * 86400, "old")
        new = _token(time.time() + 14 * 86400, "new")
        home = _response('<script src="/assets/index-abc123.js"></script>')
        old_bundle = _response(f'var token="{old}";')
        new_bundle = _response(f'var token="{new}";')
        api.client.get = mock.Mock(
            side_effect=[home, old_bundle, home, new_bundle])

        first = api.gettoken()
        second = api.gettoken()
        refreshed = api.gettoken(force=True)

        self.assertEqual(first, old)
        self.assertEqual(second, old)
        self.assertEqual(refreshed, new)
        self.assertEqual(api.client.get.call_count, 4)

    def test_initializetoken_replaces_expired_developer_token(self):
        expired = _token(time.time() - 10, "expired")
        fresh = _token(time.time() + 7 * 86400, "fresh")
        api = appleutils.AppleMusicClientAPIUtils(
            storefront="us", language="en-US", developer_token=expired)
        api.initializeclient()
        api.client.get = mock.Mock(side_effect=[
            _response('<script src="/assets/index-abc123.js"></script>'),
            _response(f'var token="{fresh}";'),
        ])

        api.initializetoken()

        self.assertEqual(api.token, fresh)
        self.assertEqual(api.client.headers["authorization"],
                         f"Bearer {fresh}")

    def test_refresh_token_updates_authorization_header(self):
        api = appleutils.AppleMusicClientAPIUtils(
            storefront="us", language="en-US")
        api.initializeclient()
        new = _token(time.time() + 7 * 86400, "new")
        with mock.patch.object(api, "gettoken", return_value=new) as gettoken:
            result = api.refresh_token()

        self.assertEqual(result, new)
        gettoken.assert_called_once_with(request_overrides=None, force=True)
        self.assertEqual(api.client.headers["authorization"],
                         f"Bearer {new}")

    def test_session_refreshes_once_on_401_and_retries(self):
        api = SimpleNamespace(token="old")

        def refresh():
            api.token = "new"
            return "new"

        api.refresh_token = mock.Mock(side_effect=refresh)
        session = appleutils._AppleMusicSession(api)
        first = mock.Mock(status_code=401)
        second = mock.Mock(status_code=200)
        with mock.patch.object(
            appleutils.requests.Session, "request",
            side_effect=[first, second],
        ) as request:
            result = session.request(
                "GET", "https://amp-api.music.apple.com/v1/test")

        self.assertIs(result, second)
        api.refresh_token.assert_called_once()
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.kwargs["headers"]["authorization"],
                         "Bearer new")

    def test_session_retries_throttled_get_only(self):
        api = SimpleNamespace(token="old")
        session = appleutils._AppleMusicSession(api)
        adapter = session.get_adapter("https://amp-api.music.apple.com")
        self.assertIn(429, adapter.max_retries.status_forcelist)
        self.assertIn(503, adapter.max_retries.status_forcelist)
        self.assertIn("GET", adapter.max_retries.allowed_methods)
        self.assertNotIn("POST", adapter.max_retries.allowed_methods)


class AppleLyricsAndTagsTests(unittest.TestCase):
    _TTML = (
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p begin="00:01.50" end="00:03.00">'
        '<span>Hello</span> <span>world</span></p>'
        '<p begin="1:02.5" end="1:04.0">Second</p>'
        '</div></body></tt>'
    )

    def test_lyrics_include_nested_spans_and_lrc_times(self):
        metadata = {
            "id": "1",
            "attributes": {"hasLyrics": True},
            "relationships": {"lyrics": {"data": [{
                "attributes": {"ttml": self._TTML}}]}},
        }
        lyrics = appleutils.AppleMusicClientDownloadSongUtils.getlyrics(
            metadata, appleutils.SyncedLyricsFormat.LRC)
        self.assertIn("[00:01.50]Hello world", lyrics.synced)
        self.assertIn("[01:02.50]Second", lyrics.synced)
        self.assertEqual(lyrics.unsynced, "Hello world\nSecond")

    def test_lyrics_endpoint_is_tried_when_relationship_is_empty(self):
        metadata = {
            "id": "1",
            "attributes": {"hasLyrics": True},
            "relationships": {"lyrics": {"data": []}},
        }
        response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": [{"attributes": {"ttml": self._TTML}}]},
        )
        api = SimpleNamespace(storefront="us", language="en-US",
                              client=mock.Mock())
        api.client.get.return_value = response
        lyrics = appleutils.AppleMusicClientDownloadSongUtils.getlyrics(
            metadata, appleutils.SyncedLyricsFormat.LRC,
            apple_music_api=api)
        self.assertIn("Hello world", lyrics.synced)
        url = api.client.get.call_args.args[0]
        self.assertTrue(url.endswith("/v1/catalog/us/songs/1/lyrics"))

    def test_lyrics_endpoint_failure_returns_none(self):
        metadata = {
            "id": "1",
            "attributes": {"hasLyrics": True},
            "relationships": {"lyrics": {"data": []}},
        }
        api = SimpleNamespace(storefront="us", language="en-US",
                              client=mock.Mock())
        api.client.get.side_effect = RuntimeError("404")
        self.assertIsNone(
            appleutils.AppleMusicClientDownloadSongUtils.getlyrics(
                metadata, appleutils.SyncedLyricsFormat.LRC,
                apple_music_api=api))

    def test_parsedate_accepts_year_only_and_rejects_garbage(self):
        self.assertEqual(
            appleutils.AppleMusicClientDownloadSongUtils.parsedate("2020"),
            appleutils.datetime.datetime(2020, 1, 1))
        self.assertIsNone(
            appleutils.AppleMusicClientDownloadSongUtils.parsedate("bad"))

    def test_playlist_tags_do_not_crash_when_track_is_not_listed(self):
        tags = appleutils.AppleMusicClientDownloadSongUtils.getplaylisttags(
            {"attributes": {"name": "Mix"},
             "relationships": {"tracks": {"data": [
                 {"id": "1"}, {"id": "2"}]}}},
            {"id": "2", "attributes": {"trackNumber": 2}})
        self.assertEqual(tags.playlist_track, 2)
        self.assertEqual(tags.playlist_title, "Mix")
        empty = appleutils.AppleMusicClientDownloadSongUtils.getplaylisttags(
            {}, {})
        self.assertEqual(empty.playlist_track, 0)


if __name__ == "__main__":
    unittest.main()

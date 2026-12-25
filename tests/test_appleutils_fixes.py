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


if __name__ == "__main__":
    unittest.main()

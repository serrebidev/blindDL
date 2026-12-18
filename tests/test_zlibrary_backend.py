# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from blinddl import book_backend, zlibrary_backend


class _Response:
    def __init__(self, payload=None, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.headers = {}

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


SESSION = {"userid": "42", "userkey": "KEY", "domain": "z-lib.gd"}


class LoginTests(unittest.TestCase):
    def test_login_stores_only_the_session_pair(self):
        payload = {"success": 1, "user": {"id": 42, "remix_userkey": "KEY"}}
        with mock.patch.object(zlibrary_backend, "_eapi",
                               return_value=(_Response(payload), "z-lib.gd")):
            session = zlibrary_backend.login("a@b.c", "secret")

        self.assertEqual(session, SESSION)
        self.assertNotIn("secret", str(session))

    def test_a_rejected_login_speaks_the_servers_words(self):
        payload = {"success": 0, "error": "Incorrect email or password"}
        with mock.patch.object(zlibrary_backend, "_eapi",
                               return_value=(_Response(payload), "z-lib.gd")):
            with self.assertRaises(zlibrary_backend.ZLibraryLoginFailed) as caught:
                zlibrary_backend.login("a@b.c", "wrong")

        self.assertIn("Incorrect email or password", str(caught.exception))


class SearchTests(unittest.TestCase):
    def test_download_without_a_sign_in_explains_where_to_sign_in(self):
        with self.assertRaises(zlibrary_backend.ZLibraryError) as caught:
            zlibrary_backend.download_url("7", "abc", None)

        self.assertIn("Settings, Accounts", str(caught.exception))

    def test_search_works_anonymously(self):
        payload = {"success": 1, "books": [
            {"id": 7, "hash": "abc", "title": "Dune", "author": "Frank Herbert",
             "year": 1965, "extension": "epub", "filesize": 1024}]}
        with mock.patch.object(zlibrary_backend, "_eapi",
                               return_value=(_Response(payload), "z-lib.gd")) as eapi:
            books = zlibrary_backend.search("dune", None)

        self.assertEqual(len(books), 1)
        self.assertIsNone(eapi.call_args.kwargs["session"])

    def test_search_maps_books_and_sends_the_session(self):
        payload = {"success": 1, "books": [
            {"id": 7, "hash": "abc", "title": "Dune", "author": "Frank Herbert",
             "year": 1965, "extension": "epub", "filesize": 1024},
            {"id": "", "hash": "", "title": "Broken"},
        ]}
        with mock.patch.object(zlibrary_backend, "_eapi",
                               return_value=(_Response(payload), "z-lib.gd")) as eapi:
            books = zlibrary_backend.search("dune", SESSION)

        self.assertEqual(len(books), 1)
        book = books[0]
        self.assertEqual(book["title"], "Dune")
        self.assertEqual(book["format"], "EPUB")
        self.assertEqual(eapi.call_args.kwargs["data"]["message"], "dune")
        self.assertIs(eapi.call_args.kwargs["session"], SESSION)

    def test_book_backend_rows_carry_the_download_ref(self):
        with mock.patch.object(zlibrary_backend, "search", return_value=[
                {"book_id": "7", "hash": "abc", "title": "Dune",
                 "author": "Frank Herbert", "year": "1965", "format": "EPUB",
                 "size_bytes": 1024}]):
            items = book_backend.search_zlibrary("dune", session=SESSION)

        item = items[0]
        self.assertEqual(item["source"], book_backend.SOURCE_ZLIBRARY)
        self.assertEqual((item["book_id"], item["book_hash"]), ("7", "abc"))

    def test_download_resolves_through_the_eapi_file_link(self):
        payload = {"success": 1, "file": {"downloadLink": "https://dl/book.epub"}}
        with mock.patch.object(zlibrary_backend, "_eapi",
                               return_value=(_Response(payload), "z-lib.gd")):
            url = zlibrary_backend.download_url("7", "abc", SESSION)

        self.assertEqual(url, "https://dl/book.epub")

    def test_a_zlibrary_row_resolves_with_the_config_session(self):
        item = {"source": book_backend.SOURCE_ZLIBRARY, "book_id": "7",
                "book_hash": "abc", "format": "EPUB", "size_bytes": 3}
        config = {"zlibrary_userid": "42", "zlibrary_userkey": "KEY",
                  "zlibrary_domain": "z-lib.gd"}
        with mock.patch.object(zlibrary_backend, "download_url",
                               return_value="https://dl/book.epub") as resolve:
            url, book_format, size = book_backend._resolve(item, config)

        self.assertEqual(url, "https://dl/book.epub")
        self.assertEqual(resolve.call_args.args[:2], ("7", "abc"))
        self.assertTrue(zlibrary_backend.signed_in(resolve.call_args.args[2]))


if __name__ == "__main__":
    unittest.main()

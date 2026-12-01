# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Sources that page their results reach the 200-row cap, not one page."""

import asyncio
import unittest
from unittest import mock

import requests

from blinddl import (adult_backend, audiobook_backend, book_backend,
                     torrent_backend)
from tests.test_book_backend import _Response


class TorrentPagingTests(unittest.TestCase):
    def test_torrent_indexers_keep_the_first_page_when_the_second_times_out(self):
        row = {"infohash": "a" * 40, "name": "Ubuntu", "title": "Ubuntu"}
        for search, payload in (
            (torrent_backend.search_torrents_csv, {"torrents": [row], "next": 7}),
            (torrent_backend.search_bitsearch,
             {"results": [row], "pagination": {"hasNext": True}}),
        ):
            with self.subTest(search=search.__name__), \
                    mock.patch.object(torrent_backend, "_http") as http:
                http.return_value.get.side_effect = [
                    _Response(payload=payload), requests.Timeout(),
                ]
                self.assertEqual(len(search("ubuntu")), 1)

    def test_torrents_csv_follows_its_cursor(self):
        pages = [
            {"torrents": [{"infohash": f"{i:040x}", "name": f"a{i}"}
                          for i in range(25)], "next": 7},
            {"torrents": [{"infohash": f"{i + 25:040x}", "name": f"b{i}"}
                          for i in range(10)], "next": None},
        ]
        with mock.patch.object(torrent_backend, "_http") as http:
            http.return_value.get.side_effect = [_Response(payload=p)
                                                 for p in pages]
            rows = torrent_backend.search_torrents_csv("ubuntu")
            calls = http.return_value.get.call_args_list

        self.assertEqual(len(rows), 35)
        self.assertNotIn("after", calls[0].kwargs["params"])
        self.assertEqual(calls[1].kwargs["params"]["after"], 7)

    def test_bitsearch_reads_a_second_page_only_when_there_is_one(self):
        def page(results, more):
            return _Response(payload={"results": results,
                                      "pagination": {"hasNext": more}})

        rows = [{"infohash": f"{i:040x}", "title": str(i), "id": i}
                for i in range(100)]
        with mock.patch.object(torrent_backend, "_http") as http:
            http.return_value.get.side_effect = [page(rows, True),
                                                 page(rows[:5], False)]
            found = torrent_backend.search_bitsearch("ubuntu")
        self.assertEqual(len(found), 105)
        self.assertEqual(
            http.return_value.get.call_args.kwargs["params"]["page"], 2)

        with mock.patch.object(torrent_backend, "_http") as http:
            http.return_value.get.return_value = page(rows[:3], False)
            torrent_backend.search_bitsearch("ubuntu")
        self.assertEqual(http.return_value.get.call_count, 1)

    def test_knaben_asks_for_the_whole_cap_at_once(self):
        with mock.patch.object(torrent_backend, "_http") as http:
            http.return_value.post.return_value = _Response(payload={"hits": []})
            torrent_backend.search_knaben("ubuntu")
        self.assertEqual(http.return_value.post.call_args.kwargs["json"]["size"],
                         torrent_backend.SEARCH_ROWS)

    def test_limetorrents_adds_seeded_pages_to_its_best_match_page(self):
        with mock.patch.object(torrent_backend, "_http") as http:
            http.return_value.get.return_value = _Response(text="")
            torrent_backend.search_limetorrents("ubuntu")
            asked = [c.args[0] for c in http.return_value.get.call_args_list]

        base = f"{torrent_backend.LIMETORRENTS_URL}/ubuntu/"
        self.assertEqual(asked[0], base)
        self.assertEqual(sorted(asked[1:]), sorted(
            f"{base}seeds/{n}/"
            for n in range(1, torrent_backend._LIMETORRENTS_PAGES + 1)))


class GayCatalogPagingTests(unittest.TestCase):
    def test_pages_follow_the_sites_own_page_links(self):
        def get(url, **_kwargs):
            number = url.rsplit("=", 1)[1] if "page=" in url else "1"
            cards = "".join(
                f'<a href="https://www.icegay.tv/movies/{number}{i}/x" '
                f'title="Movie {number}-{i}">x</a>' for i in range(60))
            pager = '<a href="/search/muscle?page=56">56</a>'
            return _Response(text=cards + pager)

        with mock.patch.object(adult_backend.requests, "get",
                               side_effect=get) as http:
            items = adult_backend._search_gay_catalog("icegay", "muscle", "gay")
            asked = sorted(c.args[0] for c in http.call_args_list)

        self.assertEqual(len(items), adult_backend.MAX_RESULTS_PER_SITE)
        # 60 a page: four pages pass the cap, never all 56.
        self.assertEqual(asked, sorted(
            ["https://www.icegay.tv/search/muscle"]
            + [f"https://www.icegay.tv/search/muscle?page={n}"
               for n in (2, 3, 4)]))

    def test_homoxxx_gets_hyphens_instead_of_an_encoded_space(self):
        with mock.patch.object(adult_backend.requests, "get",
                               return_value=_Response(text="")) as http:
            adult_backend._search_gay_catalog("homo", "straight cop", "gay")
        self.assertEqual(http.call_args.args[0],
                         "https://homo.xxx/search/straight-cop/")


class LibriVoxTests(unittest.TestCase):
    RESULT = (
        '<li class="catalog-result"><h3><a href="https://librivox.org/memoirs/">'
        'The Memoirs of Sherlock Holmes</a></h3>'
        '<p class="book-author"> <a href="https://librivox.org/author/467">'
        'Sir Arthur Conan Doyle <span class="dod-dob">(1859 - 1930)</span></a></p>'
        '<div class="download-btn"><a href="https://archive.org/compress/'
        'memoirs_2507_librivox/formats=64KBPS MP3">Download</a></div></li>'
    )

    def test_librivox_keeps_successful_pages_when_one_times_out(self):
        with mock.patch.object(audiobook_backend, "_http") as http, \
                mock.patch.object(audiobook_backend, "archive_streams",
                                  return_value=[("https://a/1.mp3", "1.mp3")]):
            http.return_value.get.side_effect = [
                _Response(payload={"results": self.RESULT,
                                   "pagination": 'data-page_number="3"'}),
                requests.Timeout(),
                _Response(payload={"results": self.RESULT.replace(
                    "memoirs_2507_librivox", "another_recording")}),
            ]
            items = audiobook_backend._search_librivox("sherlock")

        self.assertEqual([item["identifier"] for item in items],
                         ["memoirs_2507_librivox", "another_recording"])

    def test_a_word_inside_a_title_finds_the_book_and_its_chapters(self):
        with mock.patch.object(audiobook_backend, "_http") as http, \
                mock.patch.object(audiobook_backend, "archive_streams",
                                  return_value=[("https://a/1.mp3", "1.mp3"),
                                                ("https://a/2.mp3", "2.mp3")]):
            http.return_value.get.return_value = _Response(
                payload={"results": self.RESULT, "pagination": ""})
            items = audiobook_backend._search_librivox("sherlock")
            params = http.return_value.get.call_args.kwargs["params"]

        self.assertEqual(params["q"], "sherlock")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "The Memoirs of Sherlock Holmes")
        self.assertEqual(items[0]["author"], "Sir Arthur Conan Doyle")
        self.assertEqual(items[0]["source"], "LibriVox")
        self.assertEqual(items[0]["identifier"], "memoirs_2507_librivox")
        self.assertEqual(items[0]["streams"],
                         ["https://a/1.mp3", "https://a/2.mp3"])


class OpenLibraryTests(unittest.TestCase):
    def test_open_library_filters_to_public_editions_itself(self):
        with mock.patch.object(book_backend, "_http") as http:
            http.return_value.get.return_value = _Response(payload={"docs": []})
            book_backend.search_openlibrary("history (ancient")
            query = http.return_value.get.call_args.kwargs["params"]["q"]

        self.assertTrue(query.endswith(" AND ebook_access:public"))
        # The stray bracket is gone, so the group stays balanced.
        self.assertEqual(query.count("("), query.count(")"))


class SidebPagingTests(unittest.TestCase):
    def test_side_b_keeps_the_first_page_when_the_second_fails(self):
        from sideb.providers.metadata.deezer import DeezerError, DeezerMetadata

        provider = object.__new__(DeezerMetadata)
        provider._get_json = mock.AsyncMock(side_effect=[
            {"data": [{}] * 100, "next": "more"}, DeezerError("Unavailable"),
        ])
        provider._parse_track = lambda item: item

        self.assertEqual(len(asyncio.run(provider.search("love"))), 100)

    def test_side_b_reads_two_pages_of_one_hundred(self):
        from sideb.providers.metadata.deezer import DeezerMetadata

        provider = object.__new__(DeezerMetadata)
        asked = []

        async def get_json(path, params=None):
            asked.append(params)
            return {"data": [{}] * 100, "next": "more"}

        provider._get_json = get_json
        provider._parse_track = lambda item: item
        tracks = asyncio.run(provider.search("love"))

        self.assertEqual(len(tracks), 200)
        self.assertEqual([p["index"] for p in asked], [0, 100])
        self.assertTrue(all(p["limit"] == 100 for p in asked))


if __name__ == "__main__":
    unittest.main()

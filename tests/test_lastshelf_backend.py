# SPDX-License-Identifier: MIT
import unittest
from unittest.mock import Mock, patch

import requests

from blinddl import lastshelf_backend as shelf
from blinddl import torrent_engine

MD5 = "f8e1b8738bc552abe59a5b99e316b19b"
OTHER_MD5 = "a" * 32
BTIH = "b" * 40
MAGNET = f"magnet:?xt=urn:btih:{BTIH}&dn=some+torrent"
BOOK_URL = f"https://thelastshelf.org/search/#b={MD5}"


def book(**overrides):
    data = {
        "md5": MD5,
        "titulo": "Moby Dick",
        "autor": "Herman Melville",
        "extension": "mobi",
        "tamano": 1664664,
        "torrents": [
            {
                "ruta": "external/libgen_rs_fic/f_1.torrent",
                "btih": BTIH,
                "magnet": MAGNET,
                "seeders": 7,
                "tamano": 500000000,
                "contenedor": False,
                "obsoleto": False,
            }
        ],
    }
    data.update(overrides)
    return data


def catalog(data, status=200):
    response = Mock(status_code=status)
    response.json.return_value = data
    response.raise_for_status = Mock()
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(
            str(status))
    return response


class LinkTests(unittest.TestCase):
    def test_book_links_carry_the_code_in_the_fragment(self):
        self.assertTrue(shelf.is_lastshelf_url(BOOK_URL))
        self.assertTrue(shelf.is_lastshelf_url("https://www.thelastshelf.org/"))
        self.assertFalse(shelf.is_lastshelf_url("https://thelastshelf.org.evil/"))
        self.assertFalse(shelf.is_lastshelf_url("https://example.org/search/"))
        self.assertEqual(shelf.book_md5(BOOK_URL), MD5)
        self.assertEqual(
            shelf.book_md5(f"https://thelastshelf.org/search/#q=whales&b={MD5}"),
            MD5,
        )
        self.assertEqual(
            shelf.book_md5(f"https://thelastshelf.org/search/?b={MD5.upper()}"),
            MD5,
        )

    def test_links_without_a_book_code(self):
        self.assertEqual(
            shelf.book_md5("https://thelastshelf.org/search/#q=moby+dick"), "")
        self.assertEqual(shelf.book_md5("https://thelastshelf.org/"), "")
        self.assertEqual(shelf.book_md5(f"https://thelastshelf.org/#b={'z' * 32}"), "")
        with self.assertRaisesRegex(ValueError, "does not name a book"):
            shelf.resolve_uri("https://thelastshelf.org/search/#q=moby+dick")


class ResolveTests(unittest.TestCase):
    def resolve(self, data, status=200):
        with patch.object(
            requests, "get", return_value=catalog(data, status)
        ) as get:
            return shelf.resolve_uri(BOOK_URL), get

    def test_a_book_becomes_one_torrent_row_for_its_own_file(self):
        (items, title), get = self.resolve(book())
        self.assertEqual(title, "Moby Dick")
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["kind"], "torrent")
        self.assertEqual(item["source"], "The Last Shelf")
        self.assertEqual(item["infohash"], BTIH)
        self.assertEqual(item["magnet"], MAGNET)
        self.assertEqual(item["seeders"], 7)
        self.assertEqual(item["size_bytes"], 1664664)
        self.assertEqual(item["file_md5"], MD5)
        self.assertEqual(item["artist"], "Herman Melville")
        self.assertEqual(
            get.call_args.args[0],
            f"https://catalog.thelastshelf.org/api/book/{MD5}",
        )

    def test_the_best_seeded_loose_torrent_wins(self):
        def torrent(btih, seeders, size, **flags):
            entry = {
                "ruta": "x.torrent",
                "btih": btih,
                "magnet": f"magnet:?xt=urn:btih:{btih}",
                "seeders": seeders,
                "tamano": size,
                "contenedor": False,
                "obsoleto": False,
            }
            entry.update(flags)
            return entry

        data = book(torrents=[
            torrent("c" * 40, 3, 10),
            torrent("d" * 40, 9, 10),
            torrent("e" * 40, 99, 10, obsoleto=True),
            torrent("f" * 40, 99, 10, contenedor=True),
        ])
        (items, _), _get = self.resolve(data)
        self.assertEqual(items[0]["infohash"], "d" * 40)

    def test_a_magnet_that_does_not_match_its_hash_is_refused(self):
        data = book()
        data["torrents"][0]["magnet"] = "magnet:?xt=urn:btih:" + "9" * 40
        with self.assertRaisesRegex(ValueError, "no torrent holds it"):
            self.resolve(data)

    def test_bundle_only_books_say_so(self):
        data = book()
        data["torrents"][0]["contenedor"] = True
        with self.assertRaisesRegex(ValueError, "bundle torrent"):
            self.resolve(data)

    def test_books_with_no_torrent_say_so(self):
        with self.assertRaisesRegex(ValueError, "no torrent holds it"):
            self.resolve(book(torrents=[]))

    def test_unknown_books_and_catalog_failures(self):
        with self.assertRaisesRegex(ValueError, "no book with that code"):
            self.resolve({"error": "not found"}, status=404)
        with patch.object(
            requests, "get", side_effect=requests.ConnectionError("down")
        ):
            with self.assertRaisesRegex(ValueError, "did not answer"):
                shelf.resolve_uri(BOOK_URL)


class _Files:
    def __init__(self, paths):
        self._paths = paths

    def num_files(self):
        return len(self._paths)

    def file_path(self, index):
        return self._paths[index]


class _Info:
    def __init__(self, paths):
        self._files = _Files(paths)

    def files(self):
        return self._files


class _Handle:
    def __init__(self, info):
        self._info = info
        self.priorities = None

    def torrent_file(self):
        return self._info

    def prioritize_files(self, priorities):
        self.priorities = priorities


class SelectFileTests(unittest.TestCase):
    def test_only_the_file_named_for_the_book_is_wanted(self):
        handle = _Handle(_Info([
            f"bundle/{OTHER_MD5}.epub",
            f"bundle/{MD5}.mobi",
            "bundle/cover.jpg",
        ]))
        self.assertTrue(torrent_engine._select_file(handle, MD5))
        self.assertEqual(handle.priorities, [0, 4, 0])

    def test_the_code_can_sit_inside_a_longer_name(self):
        handle = _Handle(_Info([
            f"bundle/book-{MD5}-eng.epub",
            f"bundle/{OTHER_MD5}.epub",
        ]))
        self.assertTrue(torrent_engine._select_file(handle, MD5))
        self.assertEqual(handle.priorities, [4, 0])

    def test_no_matching_file_leaves_the_torrent_whole(self):
        handle = _Handle(_Info(["bundle/one.epub", "bundle/two.epub"]))
        self.assertTrue(torrent_engine._select_file(handle, MD5))
        self.assertIsNone(handle.priorities)

    def test_a_single_file_torrent_is_already_settled(self):
        handle = _Handle(_Info([f"{MD5}.epub"]))
        self.assertTrue(torrent_engine._select_file(handle, MD5))
        self.assertIsNone(handle.priorities)

    def test_missing_metadata_waits_for_the_next_poll(self):
        handle = _Handle(None)
        self.assertFalse(torrent_engine._select_file(handle, MD5))


if __name__ == "__main__":
    unittest.main()

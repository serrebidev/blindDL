# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""FlacMusic free-lossless source: matching and download flow."""

import os
import tempfile
import unittest
from unittest import mock

from blinddl import flacmusic_backend


def _item(track_id, name, artist, duration, formats=None, **extra):
    return {
        "id": track_id,
        "name": name,
        "artist": artist,
        "duration": str(duration),
        "minfo": formats or [
            {"format": "flac", "bitrate": "2000"},
            {"format": "mp3", "bitrate": "320"},
        ],
        "time": "123",
        "sign": "abc",
        **extra,
    }


class FlacMusicMatchTests(unittest.TestCase):
    def test_exact_solo_recording_beats_collaboration_version(self):
        items = [
            _item("collab", "bad guy (with Justin Bieber)",
                  "Billie Eilish&Justin Bieber", 194),
            _item("solo", "bad guy", "Billie Eilish", 192),
        ]
        ranked = flacmusic_backend.rank_candidates(
            items, {"name": "bad guy", "artistName": "Billie Eilish",
                    "durationInMillis": "194000"})
        self.assertEqual(ranked[0][0]["id"], "solo")

    def test_live_version_and_far_length_are_skipped(self):
        items = [
            _item("live", "Song (Live)", "Artist", 180),
            _item("album", "Song", "Artist", 3600),
            _item("good", "Song", "Artist", 181),
        ]
        ranked = flacmusic_backend.rank_candidates(
            items, {"name": "Song", "artistName": "Artist",
                    "durationInMillis": "180000"})
        self.assertEqual([row[0]["id"] for row in ranked], ["good"])

    def test_annotated_title_still_matches_and_flac_is_preferred(self):
        items = [_item(
            "annotated", "Song-《电影插曲》", "Artist", 180,
            formats=[
                {"format": "mp3", "bitrate": "320"},
                {"format": "flac", "bitrate": "2000"},
            ])]
        ranked = flacmusic_backend.rank_candidates(
            items, {"name": "Song", "artistName": "Artist",
                    "durationInMillis": "180000"})
        self.assertEqual(ranked[0][0]["id"], "annotated")
        self.assertEqual(ranked[0][1],
                         {"format": "flac", "bitrate": 2000})

    def test_search_queries_are_most_specific_first(self):
        queries = flacmusic_backend._search_queries({
            "name": "Longing for a Son",
            "artistName": "Majid Entezami",
            "albumName": "Zal and the Simurgh",
        })
        self.assertEqual(queries[0],
                         "Longing for a Son Majid Entezami")
        self.assertIn("Longing for a Son", queries)


class FlacMusicDownloadTests(unittest.TestCase):
    def test_download_uses_fresh_signed_url_and_saves_audio(self):
        search = mock.Mock()
        search.json.return_value = {
            "code": 0,
            "data": {"list": [_item("55", "Song", "Artist", 180)]},
        }
        search.raise_for_status = mock.Mock()
        get_url = mock.Mock()
        get_url.json.return_value = {
            "code": 0,
            "data": {"url": "https://cdn.example.test/song.flac"},
        }
        get_url.raise_for_status = mock.Mock()
        audio = mock.Mock()
        audio.raise_for_status = mock.Mock()
        audio.headers = {"Content-Length": "8"}
        audio.iter_content.return_value = [b"fLaC", b"data"]
        progress = []
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(flacmusic_backend.requests, "post",
                                   side_effect=[search, get_url]) as post, \
                 mock.patch.object(flacmusic_backend.requests, "get",
                                   return_value=audio):
                path = flacmusic_backend.download_for_attrs({
                    "name": "Song", "artistName": "Artist",
                    "durationInMillis": "180000",
                }, tmp, progress_cb=lambda done, total: progress.append(
                    (done, total)))
            self.assertTrue(path.endswith("flacmusic.flac"))
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(), b"fLaCdata")
            self.assertEqual(post.call_count, 2)
            self.assertEqual(
                post.call_args_list[1].kwargs["data"]["songid"], "55")
            self.assertEqual(
                post.call_args_list[1].kwargs["data"]["format"], "flac")
            self.assertEqual(progress, [(4, 8), (8, 8)])

    def test_expired_sign_searches_again_once(self):
        attrs = {"name": "Song", "artistName": "Artist",
                 "durationInMillis": "180000"}
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                flacmusic_backend, "find_match",
                side_effect=[(mock.Mock(), {"format": "flac", "bitrate": 2000}),
                             (mock.Mock(), {"format": "flac", "bitrate": 2000})]
            ) as find, mock.patch.object(
                flacmusic_backend, "_audio_url",
                side_effect=[flacmusic_backend.FlacMusicError("expired"),
                             "https://cdn.example.test/song.flac"],
            ) as audio_url, mock.patch.object(
                flacmusic_backend, "_download_audio"
            ) as download:
                def fake_download(url, dest, cancel):
                    with open(dest, "wb") as handle:
                        handle.write(b"fLaC")
                download.side_effect = fake_download
                path = flacmusic_backend.download_for_attrs(attrs, tmp)
            self.assertTrue(os.path.isfile(path))
            self.assertEqual(find.call_count, 2)
            self.assertEqual(audio_url.call_count, 2)


if __name__ == "__main__":
    unittest.main()

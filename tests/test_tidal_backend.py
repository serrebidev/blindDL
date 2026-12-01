# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

import json
import types
import unittest
from unittest import mock

from blinddl import tidal_backend


class TidalBackendTests(unittest.TestCase):
    def test_isrc_match_skips_tracks_that_cannot_stream(self):
        items = [
            {"id": 1, "streamReady": False, "allowStreaming": True},
            {"id": 2, "streamReady": True, "allowStreaming": True},
        ]
        with mock.patch.object(tidal_backend, "_get",
                               return_value={"items": items}) as get:
            track = tidal_backend.track_for_isrc("GBDUW0000059")

        self.assertEqual(track["id"], 2)
        self.assertEqual(get.call_args.args[3]["isrc"], "GBDUW0000059")
        self.assertIsNone(tidal_backend.track_for_isrc(""))

    def test_a_preview_manifest_is_never_used_as_the_track(self):
        def answer(_base, _token, _path, params):
            presentation = ("PREVIEW" if params["quality"] == "HI_RES_LOSSLESS"
                            else "FULL")
            return {"data": {"attributes": {
                "uri": f"https://example.test/{params['quality']}.mpd",
                "trackPresentation": presentation}}}

        with mock.patch.object(tidal_backend, "_get", side_effect=answer):
            url = tidal_backend.manifest_url(5)

        self.assertEqual(url, "https://example.test/LOSSLESS.mpd")

    def test_no_full_stream_raises_so_youtube_can_take_over(self):
        with mock.patch.object(tidal_backend, "_get", return_value={}):
            with self.assertRaises(RuntimeError):
                tidal_backend.manifest_url(5)

    def test_the_highest_resolution_flac_rendition_is_chosen(self):
        streams = {"streams": [
            {"index": 0, "codec_name": "aac", "sample_rate": "44100"},
            {"index": 3, "codec_name": "flac", "sample_rate": "44100",
             "bits_per_raw_sample": "16"},
            {"index": 4, "codec_name": "flac", "sample_rate": "44100",
             "bits_per_raw_sample": "24"},
        ]}
        completed = types.SimpleNamespace(stdout=json.dumps(streams))
        with mock.patch.object(tidal_backend.subprocess, "run",
                               return_value=completed):
            self.assertEqual(tidal_backend._best_flac_stream("x.mpd"), 4)

    def test_deezer_metadata_maps_to_the_tagger_field_names(self):
        meta = tidal_backend._gw_meta({
            "title": "Song", "isrc": "X1", "track_position": 4,
            "disk_number": 1, "release_date": "2001-03-12", "duration": 226,
            "artist": {"name": "Artist"},
            "album": {"title": "Album", "md5_image": "abc"},
        })

        self.assertEqual(meta["SNG_TITLE"], "Song")
        self.assertEqual(meta["ART_NAME"], "Artist")
        self.assertEqual(meta["ALB_TITLE"], "Album")
        self.assertEqual(meta["TRACK_NUMBER"], 4)
        self.assertEqual(meta["ALB_PICTURE"], "abc")


if __name__ == "__main__":
    unittest.main()

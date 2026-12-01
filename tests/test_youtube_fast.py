# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from blinddl import youtube_fast


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


def _player(formats, status="OK", vid="dQw4w9WgXcQ"):
    return {"playabilityStatus": {"status": status},
            "videoDetails": {"videoId": vid},
            "streamingData": {"adaptiveFormats": formats}}


class YoutubeFastTests(unittest.TestCase):
    def test_video_id_reads_every_single_video_link_form(self):
        vid = "dQw4w9WgXcQ"
        for url in (
            vid,
            f"https://www.youtube.com/watch?v={vid}&t=30s",
            f"https://youtu.be/{vid}?si=abc",
            f"https://music.youtube.com/watch?v={vid}",
            f"https://m.youtube.com/watch?v={vid}",
            f"https://www.youtube.com/shorts/{vid}",
            f"https://www.youtube.com/live/{vid}",
            f"https://www.youtube-nocookie.com/embed/{vid}",
        ):
            with self.subTest(url=url):
                self.assertEqual(youtube_fast.video_id(url), vid)
        for url in ("https://www.youtube.com/playlist?list=PL1",
                    "https://www.youtube.com/@channel",
                    "https://soundcloud.com/a/b", "", None):
            with self.subTest(url=url):
                self.assertIsNone(youtube_fast.video_id(url))

    def test_the_original_language_track_beats_a_higher_bitrate_dub(self):
        formats = [
            {"mimeType": "audio/webm", "url": "https://g/dub", "bitrate": 160000,
             "audioTrack": {"audioIsDefault": False,
                            "displayName": "French (dubbed)"}},
            {"mimeType": "audio/webm", "url": "https://g/drc", "bitrate": 150000,
             "isDrc": True, "audioTrack": {"audioIsDefault": True}},
            {"mimeType": "audio/webm", "url": "https://g/orig", "bitrate": 130000,
             "audioTrack": {"audioIsDefault": True}},
            {"mimeType": "video/mp4", "url": "https://g/video", "bitrate": 900000},
        ]
        with mock.patch.object(youtube_fast.requests, "post",
                               return_value=_Response(_player(formats))):
            stream = youtube_fast._ask("dQw4w9WgXcQ", "IOS")

        self.assertTrue(stream.startswith("https://g/orig&cpn="))

    def test_each_client_is_tried_before_giving_up_to_yt_dlp(self):
        answers = iter([
            OSError("visitor"),  # VISIONOS visitor id
            _Response(_player([], status="LOGIN_REQUIRED")),  # VISIONOS
            _Response(_player([], status="UNPLAYABLE")),  # IOS
            _Response(_player([{"mimeType": "audio/mp4",
                                "url": "https://g/vr", "bitrate": 1}])),
        ])

        def post(*_args, **_kwargs):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(youtube_fast.requests, "post", side_effect=post):
            stream = youtube_fast.audio_url("https://youtu.be/dQw4w9WgXcQ")

        # Android VR gets no playback nonce; the other two need one.
        self.assertEqual(stream, "https://g/vr")

        with mock.patch.object(youtube_fast.requests, "post",
                               side_effect=OSError("offline")):
            self.assertIsNone(
                youtube_fast.audio_url("https://youtu.be/dQw4w9WgXcQ"))


if __name__ == "__main__":
    unittest.main()

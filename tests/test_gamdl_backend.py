# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from blinddl import gamdl_backend


class GamdlBackendTests(unittest.TestCase):
    def test_find_gamdl_accepts_current_version(self):
        with (
            mock.patch.object(gamdl_backend, "_candidate_paths", return_value=["C:/gamdl.exe"]),
            mock.patch.object(os.path, "isfile", return_value=True),
            mock.patch.object(gamdl_backend, "_version", return_value=(3, 9, 1)),
        ):
            self.assertEqual(gamdl_backend.find_gamdl(), os.path.abspath("C:/gamdl.exe"))

    def test_find_gamdl_rejects_old_version(self):
        with (
            mock.patch.object(gamdl_backend, "_candidate_paths", return_value=["C:/gamdl.exe"]),
            mock.patch.object(os.path, "isfile", return_value=True),
            mock.patch.object(gamdl_backend, "_version", return_value=(3, 8, 5)),
        ):
            self.assertIsNone(gamdl_backend.find_gamdl())

    def test_download_passes_existing_apple_cookies_and_output_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            cookies = Path(tmp) / "cookies.txt"
            cookies.write_text("# Netscape", encoding="utf-8")
            process = mock.Mock()
            process.poll.side_effect = [None, 0]
            process.returncode = 0

            def fake_popen(*args, **kwargs):
                (Path(tmp) / "song.m4a").write_bytes(b"audio")
                return process

            with (
                mock.patch.object(gamdl_backend, "find_gamdl", return_value="gamdl"),
                mock.patch.object(gamdl_backend, "_version", return_value=(3, 9, 1)),
                mock.patch.object(subprocess, "Popen", side_effect=fake_popen) as popen,
                mock.patch.object(gamdl_backend.time, "sleep"),
            ):
                result = gamdl_backend.download(
                    "https://music.apple.com/ca/song/example/123",
                    tmp,
                    {"apple_music_cookies": str(cookies)},
                )

            command = popen.call_args.args[0]
            self.assertEqual(command[0], "gamdl")
            self.assertIn("--cookies-path", command)
            self.assertEqual(command[command.index("--cookies-path") + 1], str(cookies))
            self.assertEqual(command[command.index("--output-path") + 1], os.path.abspath(tmp))
            self.assertEqual(result, os.path.abspath(tmp))

    def test_download_without_a_new_file_is_a_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            cookies = Path(tmp) / "cookies.txt"
            cookies.write_text("# Netscape", encoding="utf-8")
            (Path(tmp) / "old.m4a").write_bytes(b"old")
            process = mock.Mock()
            process.poll.side_effect = [None, 0]
            process.returncode = 0
            with (
                mock.patch.object(gamdl_backend, "find_gamdl", return_value="gamdl"),
                mock.patch.object(gamdl_backend, "_version", return_value=(3, 9, 1)),
                mock.patch.object(subprocess, "Popen", return_value=process),
                mock.patch.object(gamdl_backend.time, "sleep"),
                self.assertRaisesRegex(RuntimeError, "non-empty file"),
            ):
                gamdl_backend.download(
                    "https://music.apple.com/ca/song/example/123",
                    tmp, {"apple_music_cookies": str(cookies)})

    def test_download_cancels_running_gamdl(self):
        with tempfile.TemporaryDirectory() as tmp:
            cookies = Path(tmp) / "cookies.txt"
            cookies.write_text("# Netscape", encoding="utf-8")
            cancelled = threading.Event()
            cancelled.set()
            process = mock.Mock()
            process.poll.return_value = None

            with (
                mock.patch.object(gamdl_backend, "find_gamdl", return_value="gamdl"),
                mock.patch.object(gamdl_backend, "_version", return_value=(3, 9, 1)),
                mock.patch.object(subprocess, "Popen", return_value=process),
            ):
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    gamdl_backend.download(
                        "https://music.apple.com/ca/song/example/123",
                        tmp,
                        {"apple_music_cookies": str(cookies)},
                        cancelled,
                    )

            process.terminate.assert_called_once()


class GamdlFiveTests(unittest.TestCase):
    def test_available_gamdl5_uses_saved_auth_without_cookies(self):
        with tempfile.TemporaryDirectory() as tmp:
            auth = Path(tmp) / "apple-auth.json"
            auth.write_text("{}", encoding="utf-8")
            with (
                mock.patch.object(gamdl_backend, "_find_gamdl_info",
                                  return_value=("gamdl", (5, 0, 0))),
                mock.patch.object(gamdl_backend, "_gamdl_auth_path",
                                  return_value=auth),
            ):
                self.assertTrue(gamdl_backend.available())
                self.assertFalse(gamdl_backend.available(
                    {"apple_music_cookies": os.path.join(tmp, "missing.txt")}))

    def test_available_gamdl3_needs_media_user_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            cookies = Path(tmp) / "cookies.txt"
            cookies.write_text(
                "# Netscape\n.music.apple.com\tTRUE\t/\tTRUE\t0\tfoo\tbar\n",
                encoding="utf-8")
            with mock.patch.object(
                gamdl_backend, "_find_gamdl_info",
                return_value=("gamdl", (3, 9, 1)),
            ):
                self.assertFalse(gamdl_backend.available(
                    {"apple_music_cookies": str(cookies)}))
                cookies.write_text(
                    "# Netscape\n.music.apple.com\tTRUE\t/\tTRUE\t0\t"
                    "media-user-token\ttok\n", encoding="utf-8")
                self.assertTrue(gamdl_backend.available(
                    {"apple_music_cookies": str(cookies)}))

    def test_download_gamdl5_uses_rip_and_saved_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            auth = Path(tmp) / "apple-auth.json"
            auth.write_text("{}", encoding="utf-8")
            out = Path(tmp) / "out"
            out.mkdir()
            process = mock.Mock()
            process.poll.side_effect = [None, 0]
            process.returncode = 0

            def fake_popen(*args, **kwargs):
                (out / "song.m4a").write_bytes(b"audio")
                return process

            with (
                mock.patch.object(gamdl_backend, "find_gamdl",
                                  return_value="gamdl"),
                mock.patch.object(gamdl_backend, "_version",
                                  return_value=(5, 0, 0)),
                mock.patch.object(gamdl_backend, "_gamdl_auth_path",
                                  return_value=auth),
                mock.patch.object(subprocess, "Popen",
                                  side_effect=fake_popen) as popen,
                mock.patch.object(gamdl_backend.time, "sleep"),
            ):
                result = gamdl_backend.download(
                    "https://music.apple.com/ca/song/example/123",
                    str(out), {"apple_music_format": "alac"})

            command = popen.call_args.args[0]
            self.assertEqual(command[:3], [
                "gamdl", "rip",
                "https://music.apple.com/ca/song/example/123"])
            self.assertEqual(command[command.index("--output-dir") + 1],
                             os.path.abspath(str(out)))
            self.assertIn("--temp-path", command)
            self.assertIn("--no-database", command)
            self.assertIn("--no-lyrics-file", command)
            self.assertIn("--no-progress", command)
            self.assertIn("--no-overwrite", command)
            self.assertEqual(command[command.index("--song-codec") + 1],
                             "alac")
            self.assertNotIn("--cookies-path", command)
            self.assertEqual(result, os.path.abspath(str(out)))

    def test_download_gamdl5_without_auth_tells_user_to_run_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.object(gamdl_backend, "find_gamdl",
                                  return_value="gamdl"),
                mock.patch.object(gamdl_backend, "_version",
                                  return_value=(5, 0, 0)),
                mock.patch.object(gamdl_backend, "_gamdl_auth_path",
                                  return_value=Path(tmp) / "missing.json"),
            ):
                with self.assertRaisesRegex(RuntimeError, "gamdl auth"):
                    gamdl_backend.download(
                        "https://music.apple.com/ca/song/example/123", tmp, {})


if __name__ == "__main__":
    unittest.main()
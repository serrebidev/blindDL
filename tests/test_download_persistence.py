# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from blinddl import soulseek_backend, torrent_engine
from blinddl.config import DEFAULTS
from blinddl.downloader import (
    ADD_ALREADY_ACTIVE,
    ADD_QUEUED,
    ADD_RESUMED,
    ADD_SKIPPED,
    SOULSEEK_RETRY_ATTEMPTS,
    DownloadItem,
    DownloadQueue,
    STATUS_CANCELLED,
    STATUS_DONE,
    STATUS_DOWNLOADING,
    STATUS_ERROR,
    STATUS_PAUSED,
    STATUS_QUEUED,
)
from musicdl.modules.utils.data import SongInfo


class DownloadPersistenceTests(unittest.TestCase):
    def config(self):
        config = copy.deepcopy(DEFAULTS)
        config["torrent_engine"] = False
        return config

    def test_active_and_finished_rows_survive_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            queue = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
            active = DownloadItem("Active", "soulseek", {
                "username": "friend",
                "remote_path": "Music\\Track.flac",
                "picture": b"small",
            })
            active.status = STATUS_DOWNLOADING
            done = DownloadItem("Done", "ytdlp", "https://example.invalid/media")
            done.status = STATUS_DONE
            cancelled = DownloadItem("Cancelled", "book", {"url": "example"})
            cancelled.status = STATUS_CANCELLED
            queue.items = [active, done, cancelled]
            queue._save_state()

            restored = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )

        self.assertEqual(
            [item.status for item in restored.items],
            [STATUS_QUEUED, STATUS_DONE, STATUS_CANCELLED],
        )
        self.assertEqual(restored.items[0].payload["picture"], b"small")
        self.assertEqual(restored.items[0].id, active.id)

    def test_pause_resume_and_persist_queued_download(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            queue = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
            item = queue.add_ytdlp("https://example.invalid/media", "Media")

            self.assertTrue(queue.pause(item.id))
            self.assertEqual(item.status, STATUS_PAUSED)
            self.assertTrue(item.cancel_event.is_set())

            restored = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
            paused = restored.items[0]
            self.assertEqual(paused.status, STATUS_PAUSED)
            self.assertTrue(paused.cancel_event.is_set())
            self.assertTrue(restored.resume(paused.id))
            self.assertEqual(paused.status, STATUS_QUEUED)
            self.assertFalse(paused.cancel_event.is_set())

    def test_remove_with_data_deletes_only_a_known_result(self):
        with tempfile.TemporaryDirectory() as folder:
            config = self.config()
            config["download_dir"] = folder
            queue = DownloadQueue(config, None, state_path="", start_workers=False)
            item = DownloadItem("Book", "book", {})
            item.status = STATUS_DONE
            result = Path(folder) / "book.epub"
            result.write_bytes(b"book")
            item.result_path = str(result)
            queue.items = [item]

            self.assertTrue(queue.can_delete_data(item))
            self.assertTrue(queue.remove(item.id, delete_data=True))
            self.assertFalse(result.exists())
            self.assertEqual(queue.items, [])

    def test_delete_data_refuses_the_download_root(self):
        with tempfile.TemporaryDirectory() as folder:
            config = self.config()
            config["download_dir"] = folder
            queue = DownloadQueue(config, None, state_path="", start_workers=False)
            item = DownloadItem("Unsafe", "archive", {})
            item.status = STATUS_DONE
            item.result_path = folder
            queue.items = [item]

            self.assertFalse(queue.can_delete_data(item))
            self.assertFalse(queue.remove(item.id, delete_data=True))
            self.assertIn(item, queue.items)

    def test_saved_soulseek_settings_error_is_automatically_requeued(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            queue = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
            item = DownloadItem(
                "1010 The Difference.m4a",
                "soulseek",
                {"username": "friend", "remote_path": "1010 The Difference.m4a"},
            )
            item.status = STATUS_ERROR
            item.percent = 71
            item.error = (
                "Soulseek settings changed during this transfer. Queue it again."
            )
            queue.items = [item]
            queue._save_state()

            restored = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )

        self.assertEqual(restored.items[0].status, STATUS_QUEUED)
        self.assertEqual(restored.items[0].percent, 71)
        self.assertEqual(restored.items[0].error, "")

    def test_soulseek_transient_failure_is_retried_until_success(self):
        queue = DownloadQueue(self.config(), None, state_path="", start_workers=False)
        item = DownloadItem(
            "Track", "soulseek", {"username": "friend", "remote_path": "Track.mp3"}
        )
        calls = []
        outcomes = [
            soulseek_backend.SoulseekTransientError("Cancelled"),
            soulseek_backend.SoulseekTransientError("File read error."),
        ]

        def download(payload, config, progress_cb=None, cancel_event=None,
                     keep_partial_event=None):
            calls.append(payload)
            if outcomes:
                raise outcomes.pop(0)

        with (
            mock.patch(
                "blinddl.downloader.soulseek_backend.download", side_effect=download
            ),
            mock.patch.object(item.cancel_event, "wait", return_value=False),
        ):
            queue._run_soulseek(item)

        self.assertEqual(len(calls), 3)

    def test_soulseek_transient_failure_gives_up_after_retries(self):
        queue = DownloadQueue(self.config(), None, state_path="", start_workers=False)
        item = DownloadItem(
            "Track", "soulseek", {"username": "friend", "remote_path": "Track.mp3"}
        )

        with (
            mock.patch(
                "blinddl.downloader.soulseek_backend.download",
                side_effect=soulseek_backend.SoulseekTransientError("Cancelled"),
            ) as download,
            mock.patch.object(item.cancel_event, "wait", return_value=False),
        ):
            with self.assertRaises(soulseek_backend.SoulseekError) as caught:
                queue._run_soulseek(item)

        self.assertEqual(download.call_count, SOULSEEK_RETRY_ATTEMPTS + 1)
        self.assertIn("retried", str(caught.exception))

    def test_batch_additions_persists_once_and_notifies_every_item(self):
        with tempfile.TemporaryDirectory() as folder:
            notified = []
            queue = DownloadQueue(
                self.config(),
                notified.append,
                state_path=Path(folder) / "downloads.json",
                start_workers=False,
            )
            with mock.patch.object(queue, "_save_state") as save:
                with queue.batch_additions():
                    for number in range(100):
                        queue.add_ytdlp(f"https://example/{number}", str(number))

        save.assert_called_once_with()
        self.assertEqual(len(notified), 100)
        self.assertEqual(queue.counts(), (0, 100, 0, 0))

    def test_requeueing_completed_file_is_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = DownloadQueue(
                self.config(),
                None,
                state_path=Path(folder) / "downloads.json",
                start_workers=False,
            )
            completed = queue.add_ytdlp(
                "https://example.invalid/watch?v=same", "Finished"
            )
            completed.status = STATUS_DONE
            queue._notify(completed)

            result = queue.add_ytdlp(
                "https://example.invalid/watch?v=same", "Fresh search title"
            )

        self.assertIs(result, completed)
        self.assertEqual(result.add_action, ADD_SKIPPED)
        self.assertEqual(result.status, STATUS_DONE)
        self.assertEqual(len(queue.items), 1)

    def test_requeueing_completed_file_that_was_deleted_downloads_it_again(self):
        with tempfile.TemporaryDirectory() as folder:
            config = self.config()
            config["download_dir"] = folder
            queue = DownloadQueue(
                config,
                None,
                state_path=Path(folder) / "downloads.json",
                start_workers=False,
            )
            completed = queue.add_ytdlp(
                "https://example.invalid/watch?v=deleted", "Finished"
            )
            result_path = Path(folder) / "Finished.mp3"
            result_path.write_bytes(b"audio")
            completed.result_path = str(result_path)
            completed.percent = 100
            completed.status = STATUS_DONE
            queue._notify(completed)
            result_path.unlink()

            result = queue.add_ytdlp(
                "https://example.invalid/watch?v=deleted", "Fresh search title"
            )

        self.assertIs(result, completed)
        self.assertEqual(result.add_action, ADD_QUEUED)
        self.assertEqual(result.status, STATUS_QUEUED)
        self.assertEqual(result.percent, 0)
        self.assertEqual(result.result_path, "")
        self.assertEqual(len(queue.items), 1)

    def test_requeueing_known_partial_resumes_existing_row(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = DownloadQueue(
                self.config(),
                None,
                state_path=Path(folder) / "downloads.json",
                start_workers=False,
            )
            partial = queue.add_soulseek({
                "username": "Friend",
                "remote_path": "Music\\Album\\Track.flac",
                "average_speed": 10,
            }, "Old title")
            partial.status = STATUS_CANCELLED
            partial.percent = 63
            partial.error = "cancelled"
            partial.cancel_event.set()
            queue._notify(partial)

            result = queue.add_soulseek({
                "username": "friend",
                "remote_path": "Music/Album/Track.flac",
                "average_speed": 9000,
            }, "Current title")

        self.assertIs(result, partial)
        self.assertEqual(result.add_action, ADD_RESUMED)
        self.assertEqual(result.status, STATUS_QUEUED)
        self.assertEqual(result.percent, 63)
        self.assertEqual(result.error, "")
        self.assertFalse(result.cancel_event.is_set())
        self.assertEqual(result.title, "Current title")
        self.assertEqual(result.payload["average_speed"], 9000)
        self.assertEqual(len(queue.items), 1)
        self.assertEqual(queue.counts(), (0, 1, 0, 0))

    def test_requeueing_active_file_does_not_duplicate_it(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = DownloadQueue(
                self.config(),
                None,
                state_path=Path(folder) / "downloads.json",
                start_workers=False,
            )
            active = queue.add_archive({
                "identifier": "radio-show",
                "file_name": "episode.mp3",
                "direct_url": "https://archive.invalid/old-token",
            }, "Episode")

            result = queue.add_archive({
                "identifier": "radio-show",
                "file_name": "episode.mp3",
                "direct_url": "https://archive.invalid/new-token",
                "size_bytes": 1234,
            }, "Episode")

        self.assertIs(result, active)
        self.assertEqual(result.add_action, ADD_ALREADY_ACTIVE)
        self.assertEqual(len(queue.items), 1)

    def test_same_video_url_with_different_output_is_not_a_duplicate(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = DownloadQueue(
                self.config(),
                None,
                state_path=Path(folder) / "downloads.json",
                start_workers=False,
            )
            queue.add_ytdlp("https://example.invalid/media", "Audio", True)
            queue.add_ytdlp("https://example.invalid/media", "Video", False)

        self.assertEqual(len(queue.items), 2)

    def test_collection_downloads_get_a_folder_that_survives_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            config = self.config()
            config["download_dir"] = folder
            queue = DownloadQueue(
                config, None, state_path=state, start_workers=False
            )
            loose = queue.add_ytdlp("https://example.invalid/one", "One")
            # A title that a path cannot hold is cleaned, not refused.
            grouped = queue.add_ytdlp(
                "https://example.invalid/one", "One",
                folder='Live: 2019/2020 <best>')

            self.assertEqual(loose.folder, "")
            self.assertEqual(grouped.folder, "Live 2019 2020 best")
            # Same URL, different destination: two downloads, not one.
            self.assertEqual(len(queue.items), 2)
            self.assertEqual(
                queue._out_dir(grouped),
                str(Path(folder) / "Live 2019 2020 best"),
            )
            self.assertTrue((Path(folder) / "Live 2019 2020 best").is_dir())
            self.assertEqual(queue._out_dir(loose), folder)

            restored = DownloadQueue(
                config, None, state_path=state, start_workers=False
            )
            self.assertEqual(
                sorted(item.folder for item in restored.items),
                ["", "Live 2019 2020 best"],
            )

    def test_musicdl_song_info_round_trips_without_pickle(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            queue = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
            item = DownloadItem(
                "Song", "musicdl", SongInfo(song_name="Song", source="test")
            )
            queue.items = [item]
            queue._save_state()
            restored = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
            saved_text = state.read_text(encoding="utf-8")

        self.assertIsInstance(restored.items[0].payload, SongInfo)
        self.assertEqual(restored.items[0].payload.song_name, "Song")
        self.assertNotIn("pickle", saved_text.casefold())

    def test_unsupported_payload_becomes_visible_error_instead_of_disappearing(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            queue = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
            queue.items = [DownloadItem("Opaque", "unknown", object())]
            queue._save_state()
            restored = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )

        self.assertEqual(restored.items[0].status, STATUS_ERROR)
        self.assertIn("Could not restore", restored.items[0].error)

    def test_completed_seed_is_reattached_only_when_engine_is_enabled(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            config = self.config()
            config["torrent_engine"] = True
            queue = DownloadQueue(config, None, state_path=state, start_workers=False)
            item = DownloadItem("Seed", "torrent", {"infohash": "abc"})
            item.status = STATUS_DONE
            item.seeding = True
            queue.items = [item]
            queue._save_state()
            with mock.patch.object(torrent_engine, "available", return_value=True):
                restored = DownloadQueue(
                    config, None, state_path=state, start_workers=False
                )

        self.assertEqual(restored.items[0].status, STATUS_QUEUED)
        self.assertTrue(restored.items[0].seeding)

    def test_shutdown_records_only_torrents_still_seeding(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            queue = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
            active = DownloadItem("Active seed", "torrent", {"infohash": "ABC"})
            stopped = DownloadItem("Stopped seed", "torrent", {"infohash": "DEF"})
            for item in (active, stopped):
                item.status = STATUS_DONE
                item.seeding = True
            queue.items = [active, stopped]
            with mock.patch.object(
                torrent_engine, "seeding", return_value=[("abc", "Active seed", 1, 0)]
            ):
                queue.shutdown()
            document = json.loads(state.read_text(encoding="utf-8"))

        self.assertTrue(document["items"][0]["seeding"])
        self.assertFalse(document["items"][1]["seeding"])

    def test_clear_finished_keeps_active_seed_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = DownloadQueue(
                self.config(),
                None,
                state_path=Path(folder) / "downloads.json",
                start_workers=False,
            )
            seed = DownloadItem("Seed", "torrent", {"infohash": "abc"})
            seed.status = STATUS_DONE
            seed.seeding = True
            ordinary = DownloadItem("Ordinary", "ytdlp", "url")
            ordinary.status = STATUS_DONE
            queue.items = [seed, ordinary]

            queue.remove_finished()

        self.assertEqual(queue.items, [seed])

    def test_stopping_torrent_file_seed_without_infohash_updates_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = DownloadQueue(
                self.config(),
                None,
                state_path=Path(folder) / "downloads.json",
                start_workers=False,
            )
            seed = DownloadItem(
                "Private tracker seed",
                "torrent",
                {"download_url": "https://example.invalid/private.torrent"},
            )
            seed.status = STATUS_DONE
            seed.seeding = True
            queue.items = [seed]

            changed = queue.mark_torrent_stopped(
                "computed-hash", "Private tracker seed"
            )

        self.assertTrue(changed)
        self.assertFalse(seed.seeding)

    def test_same_torrent_from_hash_and_magnet_rows_is_one_download(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = DownloadQueue(
                self.config(), None,
                state_path=Path(folder) / "downloads.json",
                start_workers=False,
            )
            infohash = "7bb911895886da54b4db91b710bae80b7c943f42"
            first = queue.add_torrent(
                {"source": "Indexer A", "infohash": infohash.upper()},
                "Release")
            second = queue.add_torrent(
                {"source": "Indexer B",
                 "magnet": f"magnet:?xt=urn:btih:{infohash}&dn=Release"},
                "Release")

        self.assertIs(second, first)
        self.assertEqual(second.add_action, ADD_ALREADY_ACTIVE)
        self.assertEqual(len(queue.items), 1)

    def test_remove_rechecks_status_atomically_before_removing(self):
        with tempfile.TemporaryDirectory() as folder:
            config = self.config()
            config["download_dir"] = folder
            queue = DownloadQueue(config, None, state_path="", start_workers=False)
            item = DownloadItem("Book", "book", {})
            item.status = STATUS_DONE
            result = Path(folder) / "book.epub"
            result.write_bytes(b"book")
            item.result_path = str(result)
            queue.items = [item]

            def start_during_delete(_item):
                # What a worker does when it picks the row up: under the
                # old check-then-remove gap this raced the removal.
                item.status = STATUS_DOWNLOADING
                return True

            with mock.patch.object(
                    queue, "_delete_result", side_effect=start_during_delete):
                removed = queue.remove(item.id, delete_data=True)

        self.assertFalse(removed)
        self.assertIn(item, queue.items)

    def test_save_state_uses_unique_temps_and_keeps_the_latest_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            queue = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
            item = DownloadItem("First", "ytdlp", "https://example.invalid/1")
            queue.items = [item]
            import os
            temps = []
            real_os_replace = os.replace

            def capture_os_replace(src, dst):
                temps.append(src)
                return real_os_replace(src, dst)

            with mock.patch("blinddl.downloader.os.replace",
                            side_effect=capture_os_replace):
                queue._save_state()
                item.title = "Latest"
                queue._save_state()

            document = json.loads(state.read_text(encoding="utf-8"))
            leftovers = [name for name in os.listdir(folder)
                         if name.endswith(".tmp")]

        self.assertEqual(document["items"][0]["title"], "Latest")
        self.assertEqual(len(temps), 2)
        self.assertEqual(len(set(temps)), 2)
        self.assertEqual(leftovers, [])

    def test_corrupt_state_is_ignored_and_can_be_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            state.write_text("not json", encoding="utf-8")
            queue = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
            self.assertEqual(queue.items, [])
            queue.items = [DownloadItem("New", "ytdlp", "url")]
            queue._save_state()
            document = json.loads(state.read_text(encoding="utf-8"))

        self.assertEqual(document["version"], 1)

    def test_non_list_items_document_loads_empty(self):
        for bad_items in (None, 42, "rows", {"title": "x"}):
            with self.subTest(items=bad_items):
                with tempfile.TemporaryDirectory() as folder:
                    state = Path(folder) / "downloads.json"
                    state.write_text(
                        json.dumps({"version": 1, "items": bad_items}),
                        encoding="utf-8",
                    )
                    queue = DownloadQueue(
                        self.config(), None, state_path=state,
                        start_workers=False,
                    )
                self.assertEqual(queue.items, [])

    def test_oversized_percent_row_recovers_and_good_rows_still_load(self):
        good = {
            "title": "Good", "kind": "ytdlp",
            "payload": "https://example.invalid/good",
            "percent": 25, "status": STATUS_DONE,
        }
        bad = dict(good, title="Bad",
                   payload="https://example.invalid/bad",
                   percent=10 ** 400)
        later = dict(good, title="Later",
                     payload="https://example.invalid/later", percent=50)
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "downloads.json"
            state.write_text(
                json.dumps({"version": 1, "items": [good, bad, later]}),
                encoding="utf-8",
            )
            queue = DownloadQueue(
                self.config(), None, state_path=state, start_workers=False
            )
        self.assertEqual(
            [item.title for item in queue.items],
            ["Good", "Recovered download", "Later"],
        )
        self.assertEqual(queue.items[0].percent, 25)
        self.assertEqual(queue.items[1].status, STATUS_ERROR)
        self.assertIn("Could not restore saved download", queue.items[1].error)
        self.assertIn("int too large", queue.items[1].error)
        self.assertEqual(queue.items[2].percent, 50)


if __name__ == "__main__":
    unittest.main()

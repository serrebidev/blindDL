# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from blinddl import config as config_module


class ConfigLoadTests(unittest.TestCase):
    def test_overlapping_saves_write_one_complete_snapshot(self):
        config = self._load({})
        first_started = threading.Event()
        second_started = threading.Event()
        snapshots = [{"download_dir": "long" * 1000}, {"download_dir": "short"}]
        config.data = snapshots[0]

        def dump(value, stream, **kwargs):
            encoded = json.dumps(value, **kwargs)
            if threading.current_thread().name == "first-save":
                stream.write(encoded[:20])
                stream.flush()
                first_started.set()
                second_started.wait(0.2)
                stream.write(encoded[20:])
            else:
                stream.write(encoded)
                stream.flush()
                second_started.set()

        first = threading.Thread(target=config.save, name="first-save")
        second = threading.Thread(target=config.save, name="second-save")
        with mock.patch.object(config_module.json, "dump", side_effect=dump):
            first.start()
            self.assertTrue(first_started.wait(2))
            config.data = snapshots[1]
            second.start()
            first.join(2)
            second.join(2)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        saved = json.loads(Path(config.path).read_text(encoding="utf-8"))
        self.assertIn(saved, snapshots)

    def _load(self, value):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "config.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        with mock.patch.object(
            config_module, "app_data_dir", return_value=temporary.name
        ):
            return config_module.Config()

    def _load_raw(self, raw):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "config.json"
        path.write_bytes(raw)
        with mock.patch.object(
            config_module, "app_data_dir", return_value=temporary.name
        ):
            return config_module.Config()

    def test_invalid_utf8_falls_back_to_defaults(self):
        config = self._load_raw(b"\xff\xfe{\"max_concurrent\": 9}")

        self.assertEqual(config["max_concurrent"], 4)
        self.assertEqual(config["search_timeout_s"], 30)

    def test_nonfinite_int_field_is_skipped_and_valid_fields_kept(self):
        config = self._load_raw(
            b'{"search_timeout_s": 1e999, "max_concurrent": 9}'
        )

        self.assertEqual(config["search_timeout_s"], 30)
        self.assertEqual(config["max_concurrent"], 9)

    def test_nonfinite_float_fields_are_skipped_and_valid_fields_kept(self):
        config = self._load_raw(
            b'{"playback_rate": 1e999, "torrent_seed_ratio": NaN,'
            b' "text_scale": 1.5}'
        )

        self.assertEqual(config["playback_rate"], 1.0)
        self.assertEqual(config["torrent_seed_ratio"], 2.0)
        self.assertEqual(config["text_scale"], 1.5)

    def test_nonfinite_config_version_still_migrates(self):
        config = self._load_raw(
            b'{"config_version": 1e999, "search_timeout_s": 12}'
        )

        self.assertEqual(config["search_timeout_s"], 12)
        self.assertEqual(config["config_version"], config_module.CONFIG_VERSION)

    def test_wrong_shaped_json_falls_back_to_defaults(self):
        config = self._load(["not", "a", "mapping"])

        self.assertEqual(config["max_concurrent"], 4)
        self.assertEqual(config["disabled_music_sources"], [])

    def test_wrong_value_types_do_not_poison_controls(self):
        config = self._load(
            {
                "config_version": "invalid",
                "max_concurrent": "many",
                "adult_sites_enabled": "yes",
                "disabled_music_sources": {},
            }
        )

        self.assertEqual(config["max_concurrent"], 4)
        self.assertFalse(config["adult_sites_enabled"])
        self.assertEqual(config["disabled_music_sources"], [])

    def test_old_default_search_timeout_migrates_to_thirty_seconds(self):
        config = self._load({"config_version": 1, "search_timeout_s": 5})

        self.assertEqual(config["search_timeout_s"], 30)
        self.assertEqual(config["config_version"], config_module.CONFIG_VERSION)

    def test_custom_search_timeout_survives_migration(self):
        config = self._load({"config_version": 1, "search_timeout_s": 12})

        self.assertEqual(config["search_timeout_s"], 12)

    def test_daily_update_check_migrates_to_twice_a_day(self):
        config = self._load({"config_version": 2, "update_check_hours": 24})

        self.assertEqual(config["update_check_hours"], 12)
        self.assertEqual(config["config_version"], config_module.CONFIG_VERSION)

    def test_a_chosen_update_interval_survives_migration(self):
        config = self._load({"config_version": 2, "update_check_hours": 48})

        self.assertEqual(config["update_check_hours"], 48)

    def test_automatic_updates_are_enabled_by_default(self):
        # auto_install_update is a legacy compatibility key; auto_update now
        # controls the complete scheduled download/install/restart workflow.
        config = self._load({})

        self.assertTrue(config["auto_update"])
        self.assertFalse(config["auto_install_update"])

    def test_environment_can_isolate_application_state(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        isolated = Path(temporary.name) / "managed-state"
        with mock.patch.dict(
            config_module.os.environ,
            {"BLINDDL_APP_DATA_DIR": str(isolated)},
        ):
            self.assertEqual(
                Path(config_module.app_data_dir()).resolve(), isolated.resolve()
            )
        self.assertTrue(isolated.is_dir())

    def test_deezer_format_defaults_to_flac(self):
        config = self._load({})

        self.assertEqual(config["deezer_format"], "flac")


if __name__ == "__main__":
    unittest.main()

# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Regressions found by reading the whole application at 0.28.5."""

import json
import os
import threading
from types import SimpleNamespace
from unittest import mock

import pytest
import requests

from blinddl import (
    applemusic_backend,
    archive_backend,
    config,
    deezer_backend,
    downloader,
    subscriptions,
    torrent_backend,
    transcript,
)


def test_a_download_can_never_delete_a_folder_it_shares(tmp_path):
    torrents = tmp_path / "torrents"
    settings = {"download_dir": str(tmp_path), "torrent_dir": str(torrents)}
    queue = SimpleNamespace(config=settings)

    def safe(path, folder=""):
        item = SimpleNamespace(result_path=str(path), folder=folder)
        return downloader.DownloadQueue._safe_result_path(queue, item)

    assert safe(tmp_path) == ""
    assert safe(torrents) == ""
    assert safe(tmp_path / "Channel", folder="Channel") == ""
    assert safe(tmp_path.parent / "elsewhere.mp3") == ""
    song = tmp_path / "Channel" / "song.mp3"
    assert safe(song, folder="Channel") == str(song)


def test_an_unreadable_saved_file_is_kept(tmp_path):
    path = tmp_path / "subscriptions.json"
    path.write_text('[{"id": "broken', encoding="utf-8")
    config.keep_unreadable(str(path))
    assert (tmp_path / "subscriptions.json.unreadable").read_text(
        encoding="utf-8") == '[{"id": "broken'


def test_releases_are_read_before_the_queue_is_locked(tmp_path):
    locked = []

    class Queue:
        def batch_additions(self):
            class Batch:
                def __enter__(self):
                    locked.append(True)

                def __exit__(self, *_exc):
                    locked.clear()
            return Batch()

    def tracks(_item, _config):
        assert not locked, "a catalogue was read with the queue locked"
        return [{"id": "t1", "title": "One"}, {"id": "t2", "title": "Two"}]

    store = subscriptions.SubscriptionStore.__new__(
        subscriptions.SubscriptionStore)
    store.queue, store.config = Queue(), {}
    albums = [{"id": "a", "kind": "deezer_album", "title": "Album"}]
    with mock.patch.object(subscriptions, "collection_tracks", tracks), \
            mock.patch.object(store, "queue_item", return_value=1):
        assert store.queue_all(albums) == (2, [])


def test_another_files_captions_are_left_alone(tmp_path):
    media = tmp_path / "Talk.mp4"
    mine = tmp_path / "Talk.en.vtt"
    other = tmp_path / "Talk.Part 2.en.vtt"
    for path in (mine, other):
        path.write_text("WEBVTT\n\n00:00.000 --> 00:01.000\nHello\n",
                        encoding="utf-8")
    assert transcript.caption_files(str(media)) == [str(mine)]
    transcript.write_transcript(str(media))
    assert other.exists()


def test_an_mp3s_year_is_written_as_v23_spells_it(tmp_path):
    from mutagen.id3 import ID3

    path = tmp_path / "a.mp3"
    path.write_bytes(b"\xff\xfb\x90\x00" + b"\0" * 413)
    deezer_backend._tag_mp3(
        str(path), {"SNG_TITLE": "T", "PHYSICAL_RELEASE_DATE": "2020-05-01"},
        None, None)
    assert "TYER" in ID3(str(path), translate=False)


def test_a_track_of_another_album_is_not_replaced(tmp_path):
    from mutagen.id3 import ID3, TALB

    path = tmp_path / "01 - Band - Intro.mp3"
    path.write_bytes((b"\xff\xfb\x90\x00" + b"\0" * 413) * 20)
    tags = ID3()
    tags.add(TALB(encoding=3, text="First"))
    tags.save(str(path))
    assert deezer_backend._own_path(str(path), "First") == str(path)
    assert deezer_backend._own_path(str(path), "Second").endswith(
        "01 - Band - Intro (Second).mp3")
    new = str(tmp_path / "new.mp3")
    assert deezer_backend._own_path(new, "Second") == new


def test_an_apple_link_without_a_country_is_understood():
    with_country = applemusic_backend.parse_apple_url(
        "https://music.apple.com/us/album/name/123")
    without = applemusic_backend.parse_apple_url(
        "https://music.apple.com/album/name/123")
    assert {**without, "url": ""} == {**with_country, "url": ""}


def test_a_download_link_that_leads_to_a_magnet_gives_the_magnet(tmp_path):
    magnet = "magnet:?xt=urn:btih:" + "a" * 40 + "&dn=It's"
    # Raised by requests itself, so its wording is the real one.
    try:
        requests.Session().get_adapter(magnet)
    except requests.exceptions.InvalidSchema as exc:
        refused = exc
    session = mock.Mock()
    session.get.side_effect = refused
    with mock.patch.object(torrent_backend, "_http", return_value=session):
        assert torrent_backend.fetch_torrent_file(
            {"download_url": "https://indexer.example/dl/1"},
            str(tmp_path)) == magnet


def test_a_torrent_date_with_an_offset_is_converted():
    assert torrent_backend._pubdate("Tue, 01 Dec 2026 12:00:00 +0200") == \
        torrent_backend._pubdate("Tue, 01 Dec 2026 10:00:00 GMT")


@pytest.mark.parametrize("paused", [True, False])
def test_only_a_pause_keeps_an_archive_part_file(tmp_path, paused):
    cancel, pause = threading.Event(), threading.Event()

    def chunks(chunk_size):
        yield b"first"
        if paused:
            pause.set()
        cancel.set()
        yield b"second"

    response = mock.MagicMock(status_code=200)
    response.__enter__.return_value = response
    response.iter_content = chunks
    session = mock.Mock()
    session.get.return_value = response
    path = str(tmp_path / "a.mp3")
    with mock.patch.object(archive_backend, "_http", return_value=session), \
            pytest.raises(archive_backend.ArchiveDownloadCancelled):
        archive_backend._download_file(
            "https://archive.example/a.mp3", path, 0, 0, None, cancel, pause)
    assert os.path.exists(path + ".part") is paused


def test_half_a_surrogate_pair_in_a_title_can_be_saved(tmp_path):
    settings = {"download_dir": str(tmp_path), "torrent_dir": "",
                "max_concurrent": 1, "auto_retry": 0}
    path = tmp_path / "downloads.json"
    queue = downloader.DownloadQueue(
        settings, lambda _item: None, state_path=str(path),
        start_workers=False)
    try:
        item = downloader.DownloadItem(
            "bad \ud83d", "url", "https://example.com/a")
        with queue._cond:
            queue.items.append(item)
        queue._save_state()
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["items"][0]["title"] == "bad \ud83d"
    finally:
        queue.shutdown()

# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Regressions found by reading the whole application at 0.28.5."""

import json
import os
import sys
import threading
from types import SimpleNamespace
from unittest import mock

import pytest
import requests

from blinddl import (
    applemusic_backend,
    archive_backend,
    browser_session,
    config,
    deezer_backend,
    describe,
    downloader,
    runtime,
    saved_queue,
    subscriptions,
    torrent_backend,
    transcript,
    ytdlp_backend,
)
from blinddl.gui import search_panel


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


def _queue(tmp_path, **kwargs):
    settings = {"download_dir": str(tmp_path), "torrent_dir": "",
                "max_concurrent": 1, "auto_retry": 0,
                "audio_format": "mp3", "video_format": "mp4"}
    return downloader.DownloadQueue(
        settings, lambda _item: None,
        state_path=str(tmp_path / "downloads.json"),
        start_workers=False, **kwargs)


def test_row_cleared_before_its_last_report_is_not_counted(tmp_path):
    queue = _queue(tmp_path)
    try:
        item = queue.add_ytdlp("https://example.com/a", "A", audio_only=True)
        item.status = downloader.STATUS_DONE
        queue.remove_completed()
        queue._notify(item)
        assert queue.counts() == (0, 0, 0, 0)
    finally:
        queue.shutdown()


def test_resume_during_a_pause_is_not_cancelled_again(tmp_path):
    queue = _queue(tmp_path)
    try:
        item = queue.add_ytdlp("https://example.com/a", "A", audio_only=True)
        states = []

        def stop(_item):
            if len(states) == 1:
                queue.pause(item.id)
            else:
                queue._wanted_workers = 0
            raise ytdlp_backend.DownloadCancelled()

        def save(force=False):
            # Resume at the first moment the row reads as paused.
            states.append(item.status)
            if item.status == downloader.STATUS_PAUSED:
                queue.resume(item.id)
                states.append(item.cancel_event.is_set())

        with mock.patch.object(queue, "_ensure_download_tools"), \
                mock.patch.object(queue, "_run_ytdlp", stop), \
                mock.patch.object(queue, "_save_state", save):
            queue._wanted_workers = 1
            queue._worker()
        assert False in states
        assert not item.cancel_event.is_set()
    finally:
        queue.shutdown()


@pytest.mark.parametrize("name, folder", [
    ("CON", "_CON"), ("aux.live", "_aux.live"), ("a" * 119 + " b", "a" * 119),
    ("Concert", "Concert"), ("", "")])
def test_folder_names_windows_refuses(name, folder):
    assert downloader.safe_folder(name) == folder


def test_finished_seed_can_be_removed_when_the_engine_is_off(tmp_path):
    queue = _queue(tmp_path)
    item = downloader.DownloadItem("Seed", "torrent", {"infohash": "abc"})
    item.status = downloader.STATUS_DONE
    item.seeding = True
    queue.items = [item]
    queue._save_state()
    restored = _queue(tmp_path)
    try:
        assert restored.remove(restored.items[0].id)
    finally:
        restored.shutdown()


def test_saved_queue_keeps_half_a_surrogate_pair_and_saves_once(tmp_path):
    path = tmp_path / "queue.json"
    queue = saved_queue.SavedQueue(str(path))
    rows = [{"id": "1", "title": "bad \ud83d"}, {"id": "2"}, {"id": "2"}]
    with mock.patch.object(
            queue, "_save_locked", wraps=queue._save_locked) as save:
        assert queue.add_many(rows, 0) == 2
    assert save.call_count == 1
    assert saved_queue.SavedQueue(str(path)).entries[0]["result"][
        "title"] == "bad \ud83d"


def test_undated_timezone_is_utc():
    assert torrent_backend._timestamp("1970-01-02T00:00:00") == 86400


def _local_state(folder, state):
    (folder / "Local State").write_text(json.dumps(state), encoding="utf-8")


def _read_local_state(folder):
    return json.loads((folder / "Local State").read_text(encoding="utf-8"))


@pytest.mark.parametrize("before", [None, True, False])
def test_remote_debugging_setting_goes_back_after_the_browser_exits(
        tmp_path, before):
    setting = {} if before is None else {"user-enabled": before}
    _local_state(tmp_path, {"devtools": {"remote_debugging": setting}})
    previous = browser_session._enable_remote_debugging(str(tmp_path))
    running = [True, True, False]

    def in_use(_path):
        if len(running) == 1:
            return False
        running.pop(0)
        if len(running) == 1:  # written from memory as the browser exits
            _local_state(tmp_path, {"new": 1, "devtools": {
                "remote_debugging": {"user-enabled": True}}})
        return True

    with mock.patch.object(browser_session, "_profile_in_use", in_use):
        browser_session._restore_remote_debugging(str(tmp_path), previous)
    assert _read_local_state(tmp_path) == {
        "new": 1, "devtools": {"remote_debugging": setting}}


def test_one_unreachable_browser_does_not_stop_the_others():
    working = mock.Mock()
    with mock.patch.object(
            browser_session, "_chromium_candidates",
            return_value=[("One", "a", "x"), ("Two", "b", "y")]), \
        mock.patch.object(
            browser_session, "_open_browser",
            side_effect=[ConnectionRefusedError("refused"), working]):
        assert browser_session._capture(
            "x", lambda _browser, label: label, None) == "Two"
    working.close.assert_called_once()


def test_cookie_from_a_lookalike_domain_is_not_used():
    cookies = [{"name": "arl", "value": "bad", "domain": "notdeezer.com"},
               {"name": "arl", "value": "good", "domain": ".deezer.com"}]
    with mock.patch.object(
            browser_session, "_chromium_candidates",
            return_value=[("One", "a", "x")]), \
        mock.patch.object(browser_session, "_open_browser"), \
        mock.patch.object(
            browser_session, "_all_cookies", return_value=cookies):
        assert browser_session.extract_cookie_value(
            "arl", ["deezer.com"]) == ("good", "One")


def test_a_description_prompt_reaches_claude_on_stdin(tmp_path, monkeypatch):
    script = tmp_path / "echo.py"
    script.write_text(
        "import sys; print(sys.argv[1:], sys.stdin.read())", encoding="utf-8")
    if os.name == "nt":  # how npm installs it
        # A very long PATH can break a cmd AutoRun script, not this code.
        monkeypatch.setenv(
            "PATH", os.path.join(os.environ["SYSTEMROOT"], "System32"))
        tool = tmp_path / "claude.cmd"
        tool.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        tool = tmp_path / "claude"
        tool.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
            encoding="utf-8")
        tool.chmod(0o755)
    with mock.patch.object(describe.shutil, "which", return_value=str(tool)):
        said = describe.ask_claude("one | two\nthree")
    assert said.split() == [
        "['-p',", "'--allowedTools',", "'Read']", "one", "|", "two", "three"]


def test_a_file_that_cannot_be_opened_is_announced():
    said = []

    def refuse(path):
        raise OSError(1155, "No application is associated")

    runtime.open_or_announce(refuse, os.path.join("a", "b.djvu"), said.append)
    assert said == ["Could not open b.djvu: No application is associated"]


def test_soulseek_availability_sort_puts_free_slots_first():
    rows = [
        {"title": "a", "source": "Soulseek", "queue_size": 9},
        {"title": "b", "source": "Soulseek", "queue_size": 2},
        {"title": "c", "source": "Soulseek", "has_free_slots": True},
    ]
    ordered = search_panel._sorted_results(
        rows, search_panel.SORT_SITE, search_panel.ENGINE_SOULSEEK_AUDIO)
    assert [row["title"] for row in ordered] == ["c", "b", "a"]


def test_an_empty_last_site_ends_the_search():
    said = []
    panel = SimpleNamespace(
        closing=False, done=True, timer=mock.Mock(), stop_btn=mock.Mock(),
        frame=SimpleNamespace(announce=said.append), _pending=list,
        _result_count=lambda: "3 results",
        _pending_phrase=lambda: "All sites finished.")
    search_panel.SearchPanel._tick(panel, None)
    panel.stop_btn.Disable.assert_called_once()
    assert said == ["3 results. All sites finished."]


def _sideb_track(title="Snowman", artist="Sia", duration=165):
    from sideb.models.track import Album, Artist, Track

    singer = Artist(id="1", name=artist)
    return Track(id="9", title=title, artist=singer, duration=duration,
                 album=Album(id="2", title="Album", artist=singer), isrc="X")


def _song(video, title, artist, seconds):
    return {"videoId": video, "title": title, "artists": [{"name": artist}],
            "duration_seconds": seconds}


@pytest.mark.parametrize("results, picked", [
    # YouTube Music answers an unknown query with anything at all.
    ([_song("noise", "Aerials", "System Of A Down", 165)], None),
    # The right artist is not the right song.
    ([_song("other", "Chandelier", "Sia", 165)], None),
    ([_song("cover", "Snowman", "Somebody Else", 190)], None),
    ([_song("cover", "Snowman", "Somebody Else", 165),
      _song("right", "Snowman (feat. A Guest)", "Sia", 168)], "right"),
    ([_song("script", "Snowman", "\u30b7\u30fc\u30a2", 165)], "script"),
])
def test_side_b_never_saves_a_different_song(results, picked):
    from sideb.providers.audio import youtube

    api = mock.Mock()
    api.search.side_effect = lambda query, filter, **_k: (
        [] if filter == "artists" else results)
    with mock.patch.object(youtube, "YTMusic", return_value=api):
        assert youtube.YouTubeAudio()._search_video_id(_sideb_track()) == picked


def test_side_b_titles_match_across_guests_and_quotes():
    from sideb.providers.audio.youtube import _titles_match

    assert _titles_match("Santa, Can\u2019t You (feat. A)", "Santa, Can't You (with B)")
    assert not _titles_match("???", "Anything")


@pytest.mark.parametrize("wanted", ["m4a", "opus"])
def test_side_b_downloads_the_chosen_audio_format(tmp_path, monkeypatch, wanted):
    from sideb.providers.audio import youtube

    seen = {}

    class Downloader:
        def __init__(self, options):
            seen.update(options)

        def __enter__(self):
            return self

        def __exit__(self, *_error):
            return None

        def download(self, _urls):
            (tmp_path / "9.webm").write_bytes(b"x")

    (tmp_path / "9.m4a.part").write_bytes(b"left by an earlier attempt")
    monkeypatch.setattr(youtube, "YTMusic", mock.Mock())
    monkeypatch.setattr(youtube.yt_dlp, "YoutubeDL", Downloader, raising=False)
    audio = youtube.YouTubeAudio(audio_format=wanted)
    path = audio._download_sync(_sideb_track(), "id", tmp_path / "9", None)
    assert path.name == "9.webm"
    assert seen["format"].startswith("bestaudio[ext=m4a]") == (wanted == "m4a")


def test_a_failed_album_lookup_keeps_the_track_s_own_album():
    from sideb.providers.metadata.deezer import DeezerMetadata

    track = DeezerMetadata._parse_track(
        {"id": 1, "title": "Song", "artist": {"name": "A"},
         "album": {"id": 2, "title": "Record", "cover_xl": "http://c"}},
        album_hint={})
    assert (track.album.title, track.album.cover_url_xl) == ("Record", "http://c")


def test_cookies_come_from_the_exact_site():
    from blinddl.app_bound import host_matches

    assert host_matches(".deezer.com", ["deezer.com"])
    assert host_matches("www.deezer.com", [".deezer.com"])
    assert not host_matches("notdeezer.com", ["deezer.com"])
    assert not host_matches(None, ["deezer.com"])


def test_one_slow_ffmpeg_answer_is_not_remembered(monkeypatch):
    import subprocess

    monkeypatch.setattr(applemusic_backend, "_FFMPEG_DECRYPTION_KEYS_SUPPORT", None)
    answers = [subprocess.TimeoutExpired("ffmpeg", 15),
               SimpleNamespace(stdout="-decryption_keys", stderr="")]
    monkeypatch.setattr(applemusic_backend.subprocess, "run",
                        mock.Mock(side_effect=answers))
    assert applemusic_backend._ffmpeg_supports_decryption_keys() is False
    assert applemusic_backend._ffmpeg_supports_decryption_keys() is True


def test_missing_ffprobe_is_named(monkeypatch):
    from blinddl import tidal_backend

    monkeypatch.setattr(tidal_backend.subprocess, "run",
                        mock.Mock(side_effect=FileNotFoundError(2, "no file")))
    with pytest.raises(RuntimeError, match="ffprobe was not found"):
        tidal_backend._best_flac_stream("http://x")


def test_an_unreachable_site_is_an_error_and_not_an_empty_answer(monkeypatch):
    from blinddl import bandcamp_backend, mixcloud_backend

    down = mock.Mock(side_effect=requests.ConnectionError("down"))
    monkeypatch.setattr(bandcamp_backend.requests, "get", down)
    monkeypatch.setattr(mixcloud_backend.requests.Session, "get", down)
    for backend in (bandcamp_backend, mixcloud_backend):
        with pytest.raises(requests.ConnectionError):
            backend.search("house")

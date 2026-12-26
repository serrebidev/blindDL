# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Persistent configuration stored in the platform's application-data path."""

import copy
import json
import math
import os
import shutil
import threading

from platformdirs import user_config_dir

from . import APP_NAME


def app_data_dir():
    # Release self-tests and managed deployments can isolate state without
    # changing the user's real roaming profile. This is read at call time so
    # a frozen process respects the environment supplied by its launcher.
    path = os.environ.get("BLINDDL_APP_DATA_DIR") or user_config_dir(
        APP_NAME, appauthor=False, roaming=True
    )
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(path, exist_ok=True)
    return path


def keep_unreadable(path):
    """Keep a copy of a saved file that could not be read.

    The next save writes over it, and a damaged file is often one that can
    still be mended by hand -- a followed list lost for good is not.
    """
    try:
        shutil.copy2(path, path + ".unreadable")
    except OSError:
        pass


# Saved configs carry every key, so a changed default would never reach a
# user who has run blindDL before. This is how one is handed on anyway.
CONFIG_VERSION = 3

DEFAULTS = {
    # Where finished downloads go.
    "download_dir": os.path.join(os.path.expanduser("~"), "Music", APP_NAME),
    # Prefer audio-only extraction (via ffmpeg) over full video.
    "audio_only": True,
    # Audio container/codec used when audio_only is on: mp3, m4a, flac, wav,
    # opus... "original" keeps whatever the site already serves, so nothing is
    # re-encoded and no quality is lost.
    "audio_format": "mp3",
    # Container used when a full video is downloaded: mp4, mkv, avi, x265
    # (re-encoded small for long-term storage), or "original" to keep
    # whatever container the streams come in.
    "video_format": "mp4",
    # Tallest video picture to download, in lines (1080, 720...). 0 takes
    # the best the site has, which can mean 4K or 8K files.
    "max_video_height": 0,
    # Write title, uploader, chapters and cover art into files downloaded
    # through yt-dlp (YouTube and the other video sites).
    "embed_metadata": True,
    # Save the captions a site provides beside the download as a plain text
    # transcript: every line once, a paragraph at each pause, for reading,
    # searching, or a Braille display. It costs one extra request per
    # download, made after the media itself is safely on disk.
    "save_transcript": False,
    # SponsorBlock categories cut out of YouTube downloads: sponsor,
    # selfpromo, interaction, intro, outro, preview, music_offtopic, filler.
    # Empty leaves every video whole.
    "sponsorblock_remove": [],
    # Speed of the built-in player, remembered between tracks. 1.0 is normal.
    "playback_rate": 1.0,
    # What the player does with an audio description written beside a
    # download: "pause" stops the picture while it is read, "duck" reads it
    # over the sound at a third of the volume, and "off" leaves it alone.
    "description_mode": "pause",
    # Text size for every window, as a multiple of the platform's own:
    # 1.0 is normal, and View, Bigger text steps it up. Remembered, so a
    # large screen setup does not have to be redone every morning.
    "text_scale": 1.0,
    # Maximum simultaneous downloads. No hard cap beyond this user setting.
    "max_concurrent": 4,
    # Ask the operating system not to sleep while anything is downloading.
    # A queue or a long playlist started before bed is the reason this
    # exists; the hold is let go the moment the queue is empty, and it dies
    # with blindDL, so a crash cannot leave a computer that will not sleep.
    "keep_awake": True,
    # Take a download out of the Finished downloads list once it has
    # completed, and an upload out of Finished uploads once the other side
    # has the file. Off by default. Downloads that failed or were cancelled
    # are never cleared automatically: their row is the only place the error
    # can be read.
    "auto_clear_finished": False,
    # What a search asks its sites for: "relevance" (each site's own best
    # match), "recent" or "popular". This goes out with the query rather than
    # rearranging the answer, so it decides which results arrive at all. Not
    # every site can sort; the ones that cannot are named after the search.
    "search_order": "relevance",
    # What a music search matches on: "best" (anything), "track", "album" or
    # "artist". Album is the one that changes the shape of the answer -- its
    # results are whole releases, and downloading one takes every track on
    # it. Sites with no field search are named after the search, exactly as
    # with search_order above.
    "search_kind": "best",
    # What an Artist search looks for: "all" (songs, albums, and playlists
    # about the artist), or just "songs", "albums", or "playlists". Only the
    # catalogue services (Deezer and Apple Music) can answer this.
    "artist_scope": "all",
    # How the Subscriptions list is arranged: "added", "title", "site",
    # "checked", "stale", "tracked" or "enabled". Purely a view setting -- it
    # never changes which subscriptions are checked or in what order.
    "subs_sort": "added",
    # Seconds a music search waits for each site before giving up on it.
    # Sites are searched in parallel, so this is roughly how long a music
    # search takes. Raise it to reach slower sites.
    "search_timeout_s": 30,
    # Music sites the user switched off, by musicdl source name. Empty means
    # search everything -- including sites added by future musicdl updates,
    # which is why the off list is stored rather than the on list.
    "disabled_music_sources": [],
    # Adult sites the user switched off. These are separate from music
    # sources so the two provider lists can be configured independently.
    "disabled_adult_sources": [],
    # Book libraries the user switched off, by book_backend source name.
    "disabled_book_sources": [],
    # Audiobook sites the user switched off, by audiobook_backend source name.
    "disabled_audiobook_sources": [],
    # Internet Archive media collections the user switched off, by
    # archive_backend category name.
    "disabled_archive_sources": [],
    # Torrent indexers the user switched off, by torrent_backend source name.
    "disabled_torrent_sources": [],
    # Move torrent bytes inside blindDL (libtorrent) instead of handing the
    # magnet to the BitTorrent client the user already has. Off by default:
    # a user with qBittorrent or Deluge set up already has somewhere for
    # torrents to go, and blindDL should not quietly take that over.
    "torrent_engine": False,
    # Where the built-in engine saves torrents. Empty means the ordinary
    # download folder; torrents earn their own setting because they keep
    # seeding after they finish, and that is often a different disk.
    "torrent_dir": "",
    # The qBittorrent version blindDL reports to trackers and peers, as
    # "5.2.3". Empty means the newest release, looked up once a day -- which
    # is what keeps blindDL off the "client too old" list some trackers keep.
    "torrent_client_version": "",
    # Last looked-up qBittorrent release, and when it was looked up. These
    # are a cache, not preferences.
    "torrent_client_version_cache": "",
    "torrent_client_version_checked": 0,
    # Swarm speed limits in KiB per second. 0 means unlimited.
    "torrent_max_down_kib": 0,
    "torrent_max_up_kib": 0,
    # How many torrents transfer at once. The rest queue inside the engine.
    "torrent_max_active": 3,
    # Peer connections across all torrents.
    "torrent_max_connections": 500,
    # Incoming port. 0 picks a random one, which is what a client does when
    # it has no reason to prefer a fixed port.
    "torrent_port": 0,
    # Ask the router to forward that port (UPnP and NAT-PMP). Without it,
    # only peers blindDL connects to first can be reached.
    "torrent_port_forward": True,
    # DHT, local peer discovery and peer exchange: the ways a swarm is found
    # without a tracker. Private trackers switch these off per torrent on
    # their own, whatever this says.
    "torrent_dht": True,
    # "prefer", "require" or "off". Encryption hides the protocol from an
    # ISP shaping BitTorrent; requiring it drops peers that cannot do it.
    "torrent_encryption": "prefer",
    # Take pieces in order, so a file can be played before it finishes.
    # Slower overall, which is why it is off unless asked for.
    "torrent_sequential": False,
    # Stop seeding at this share ratio. 0 seeds until blindDL exits.
    "torrent_seed_ratio": 2.0,
    # Stop seeding this many minutes after the download finishes. 0 = no
    # time limit.
    "torrent_seed_minutes": 0,
    # Proxy for swarm traffic: "socks5://host:port", optionally with
    # user:password. Empty means a direct connection.
    "torrent_proxy": "",
    # Delete the partial files when a torrent is cancelled. Off keeps them,
    # so re-queueing the same torrent picks up where it stopped.
    "torrent_delete_partial": True,
    # The user's own indexer feeds, each {"name", "url", "api_key"}. One
    # entry can be a whole Prowlarr or Jackett instance, which is how private
    # trackers are reached: that tool already holds the login and the passkey,
    # so blindDL never stores a tracker password of its own.
    "torznab_feeds": [],
    # Soulseek is an optional peer-to-peer source. When enabled, it adds its
    # own audio, video, book, and torrent Search choices and keeps one
    # connection alive for downloads, uploads, and library search replies.
    "soulseek_enabled": False,
    "soulseek_username": "",
    "soulseek_password": "",
    # The ordinary blindDL Library is public on Soulseek by default. Extra
    # folders let users share media that lives elsewhere without changing the
    # download location.
    "soulseek_share_library": True,
    "soulseek_shared_folders": [],
    "soulseek_description": "",
    # aioslsk listens on a clear and an obfuscated TCP port. UPnP makes those
    # ports reachable without manual router configuration.
    "soulseek_listen_port": 60000,
    "soulseek_obfuscated_port": 60001,
    "soulseek_upnp": True,
    "soulseek_obfuscate": False,
    # Transfer rates are presented consistently with the Torrents page, in
    # KiB/s. Zero means unlimited.
    "soulseek_upload_slots": 2,
    "soulseek_max_upload_kib": 0,
    "soulseek_max_download_kib": 0,
    # One network search can contain many thousands of individual files. This
    # cap keeps the accessible results list responsive.
    "soulseek_max_results": 500,
    # Retry a peer transfer that makes no progress for this many seconds.
    # Zero disables stalled-transfer detection.
    "soulseek_stale_timeout_s": 30,
    # Rooms joined from the Chat tab are restored by aioslsk after reconnects.
    "soulseek_rooms": [],
    # Names in this subset were joined/created as private rooms. Keeping the
    # flag separately preserves compatibility with existing room-name lists.
    "soulseek_private_rooms": [],
    # Soulseek friends are tracked for presence and shown in Messages.
    "soulseek_friends": [],
    # Users granted a free-slot preference are ranked with friends by
    # aioslsk's uploader, but stay independent from the visible friend list.
    "soulseek_priority_users": [],
    # Peers who share nothing themselves are refused uploads. Friends and
    # free-slot priority users are always allowed, whatever they share.
    "soulseek_block_leechers": True,
    # Anna's Archive membership key. Empty means downloads are resolved
    # through the public LibGen mirrors instead of the fast partner servers.
    "annas_archive_key": "",
    # Z-Library session: the remix_userid/remix_userkey pair its mobile API
    # returns at login (Settings, Accounts). The password is never stored.
    # Empty means Z-Library contributes nothing to a book search.
    "zlibrary_userid": "",
    "zlibrary_userkey": "",
    "zlibrary_domain": "",
    # Master privacy/content switch. Adult integrations are hidden until the
    # user explicitly enables them in Settings.
    "adult_sites_enabled": False,
    # Optional browser profile whose cookies yt-dlp may read for sites the
    # user is already signed into. Empty means no browser-cookie access;
    # "auto" (the opt-in) detects and reads any installed browser instead of
    # one named browser. A URL still loads without cookies when neither is
    # set, so a missing browser never fails the request.
    "cookies_from_browser": "",
    # Optional Netscape cookies.txt exported from a browser (Settings,
    # General, Copy from browser). When set, yt-dlp uses this file for
    # YouTube and other signed-in sites instead of re-reading the browser
    # live, which also sidesteps app-bound encryption.
    "cookies_file": "",
    # Paths only: session secrets remain in user-controlled JSON files rather
    # than being copied into blindDL's config.
    "onlyfans_auth_file": "",
    "justforfans_auth_file": "",
    # Deezer ARL cookie: unlocks native FLAC/MP3 320 downloads and Deezer's
    # word-level (karaoke) lyrics. Empty = Side B audio and LRCLIB lyrics.
    "deezer_arl": "",
    # What ARL-backed Deezer downloads are saved as: "flac" takes Deezer's
    # lossless master, "mp3_320" asks for 320 kbps directly. Either way the
    # download walks down Deezer's own 320/256/128 ladder when the account
    # cannot serve the chosen quality, so a free account's ARL still gets
    # the track natively at the best bitrate it can.
    "deezer_format": "flac",
    # Apple Music cookies file (Netscape format): downloads from Apple's own
    # stream (songs, albums, and playlists). Export browser cookies while
    # logged in at music.apple.com. Empty = free fallback: catalogue metadata
    # is matched to TIDAL by ISRC, then FlacMusic, then YouTube Music when the
    # earlier sources do not have the recording.
    "apple_music_cookies": "",
    # What Apple Music downloads are saved as: "m4a" keeps Apple's AAC,
    # "alac" asks for lossless ALAC in an M4A container, and the "mp3_*"
    # values re-encode through LAME (V0 and V2 are VBR quality settings,
    # mp3_320 a constant bitrate).
    "apple_music_format": "m4a",
    # Two-letter Apple Music storefront used for searches and links without
    # a country code. Links that name their own storefront keep it.
    "apple_music_storefront": "us",
    # Whether blindDL has already offered to open torrent files and magnet
    # links. The offer is made once, with "Don't ask again" already ticked,
    # so saying no is the end of it; the Torrents settings page keeps a
    # button for anyone who changes their mind. Unticking the box is what
    # asks to be reminded next time.
    "torrent_assoc_prompted": False,
    # Embed synced lyrics into Side B (Deezer) downloads.
    "sideb_lyrics": True,
    # Look music downloads up on MusicBrainz and TheAudioDB to fill in the
    # tags the site itself did not carry -- album artist, track and disc
    # numbers, year, genre, artwork and the MusicBrainz ids a library files
    # by. What the site did send is always written; this only adds to it, at
    # the cost of a second or two per file. Off writes the site's own
    # metadata and nothing more.
    "music_metadata_lookup": True,
    # Closing the window hides blindDL in the system tray instead of exiting,
    # so queued downloads, seeding torrents and subscription checks keep
    # running. File > Exit, and the tray's own Exit, always exit for real.
    "minimize_to_tray": True,
    # Minimizing the window puts it in the tray as well, rather than on the
    # taskbar. Both are on by default and either can be switched off.
    "tray_on_minimize": True,
    # Global hotkey that shows the main window or hides it in the tray, from
    # anywhere: "Ctrl+Alt+B" by default. Empty switches it off. Written as
    # modifiers plus one key, e.g. "Ctrl+Shift+F9". The Windows key is not
    # usable: Windows reserves Win+letter combinations for itself (Win+B
    # opens the notification area), so the system never hands them to an
    # application.
    "global_hotkey": "Ctrl+Alt+B",
    # Open the main window maximized on launch.
    "start_maximized": False,
    # Say status-bar messages out loud through the screen reader as they
    # appear, instead of leaving them to be found with NVDA+End. On by
    # default: the status bar is where blindDL says a search finished or a
    # download failed, and neither should have to be gone looking for.
    "speak_status": True,
    # Play a short sound when a download finishes, and a different one when
    # one fails. A finish is already announced in words, but words land in
    # the middle of whatever the screen reader is reading; a sound carries
    # from another window without taking the reader's turn. A burst of
    # finishes plays one sound, not one each.
    "sounds_enabled": True,
    # Sounds to play instead of the two blindDL ships. Empty means the
    # shipped one; a path that no longer exists falls back to it as well.
    "sound_download_complete": "",
    "sound_download_failed": "",
    # How often subscriptions are checked for new items, in hours.
    "sub_check_hours": 6,
    # Automatically check runtime components. Frozen builds update them only
    # as part of a complete blindDL release. The check runs once at startup
    # whatever the interval below says, so a release that landed while
    # blindDL was closed is found when it opens rather than hours later.
    "auto_update": True,
    # Legacy mirror of auto_update, retained so older saved configs remain
    # readable. The General settings page now presents one unambiguous option.
    "auto_install_update": False,
    # Hours between automatic update checks after the one at startup.
    "update_check_hours": 12,
    # Timestamp (unix) of the last automatic update check; 0 = never.
    "last_update_check": 0,
    # Bumped when a default changes in a way an existing config should follow.
    # See _migrate below.
    "config_version": CONFIG_VERSION,
}


class Config:
    def __init__(self):
        self.path = os.path.join(app_data_dir(), "config.json")
        self.data = copy.deepcopy(DEFAULTS)
        self._save_lock = threading.Lock()
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                saved = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            keep_unreadable(self.path)
            return
        if not isinstance(saved, dict):
            keep_unreadable(self.path)
            return
        for key, value in saved.items():
            if key not in self.data:
                continue
            default = self.data[key]
            if isinstance(default, bool):
                if not isinstance(value, bool):
                    continue
            elif isinstance(default, int):
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                if isinstance(value, float) and not math.isfinite(value):
                    continue
                try:
                    value = int(value)
                except (OverflowError, ValueError):
                    continue
            elif isinstance(default, float):
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                try:
                    value = float(value)
                except (OverflowError, ValueError):
                    continue
                if not math.isfinite(value):
                    continue
            elif not isinstance(value, type(default)):
                continue
            self.data[key] = value
        try:
            from_version = int(saved.get("config_version", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            from_version = 0
        self._migrate(from_version)

    def _migrate(self, from_version):
        """Carry changed defaults into a config written by an older blindDL.

        Only for defaults that flipped, and only once: a user who turns the
        setting back off keeps it off, because the version has moved on by
        then and the migration never runs again.
        """
        if from_version >= CONFIG_VERSION:
            return
        if from_version < 1:
            # Closing to the tray became the default once torrents could keep
            # seeding after the window went away.
            self.data["minimize_to_tray"] = True
            self.data["tray_on_minimize"] = True
        if from_version < 2 and self.data["search_timeout_s"] == 5:
            # Five seconds was too short for all music providers to get a
            # useful chance to answer. Preserve any timeout the user chose.
            self.data["search_timeout_s"] = 30
        if from_version < 3 and self.data["update_check_hours"] == 24:
            # Twice a day rather than once, so a release is picked up the
            # same day it lands. An interval the user chose is left alone.
            self.data["update_check_hours"] = 12
        self.data["config_version"] = CONFIG_VERSION
        self.save()

    def save(self):
        with self._save_lock:
            temporary = self.path + ".tmp"
            try:
                with open(temporary, "w", encoding="utf-8", newline="\n") as f:
                    json.dump(self.data, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
                os.replace(temporary, self.path)
            except OSError:
                try:
                    os.remove(temporary)
                except OSError:
                    pass

    def __getitem__(self, key):
        return self.data[key]

    def __setitem__(self, key, value):
        self.data[key] = value

    def __contains__(self, key):
        return key in self.data

    def get(self, key, default=None):
        return self.data.get(key, default)

# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Download-from-URL tab: paste a media, collection, or podcast URL."""

import threading

import wx

from .. import (
    adult_backend,
    applemusic_backend,
    deezer_backend,
    filehost_backend,
    lastshelf_backend,
    podcast_archiver,
    preview,
    sideb_backend,
    soulseek_backend,
    ytdlp_backend,
)
from ..downloader import addition_summary
from .format_dialog import FormatDialog
from .item_picker_dialog import ItemPickerDialog
from .media_player import MediaPlayerPanel
from .podcast_archiver_dialog import PodcastArchiverDialog


class UrlPanel(wx.Panel):
    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        self.play_token = None
        self.closing = False

        sizer = wx.BoxSizer(wx.VERTICAL)

        label = wx.StaticText(self, label="&URL:")
        self.url_text = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.url_text.SetName("Media, file share or podcast URL")
        self.url_text.Bind(wx.EVT_TEXT_ENTER, self.on_download)

        self.format_radio = wx.RadioBox(
            self, label="Media format", choices=["Audio", "Video", "Original file"],
            majorDimension=1, style=wx.RA_SPECIFY_ROWS,
        )
        self.format_radio.SetSelection(0 if frame.config["audio_only"] else 1)

        self.download_btn = wx.Button(self, label="&Download")
        self.download_btn.Bind(wx.EVT_BUTTON, self.on_download)
        self.play_btn = wx.Button(self, label="&Play URL")
        self.play_btn.SetHelpText(
            "Plays this URL without adding it to the download queue.")
        self.play_btn.Bind(wx.EVT_BUTTON, self.on_play_url)
        self.exact_btn = wx.Button(self, label="Choose an e&xact stream...")
        self.exact_btn.SetHelpText(
            "Lists every stream this link offers and downloads the one you "
            "choose exactly as the site serves it, with nothing converted."
        )
        self.exact_btn.Bind(wx.EVT_BUTTON, self.on_exact_stream)
        self.player = MediaPlayerPanel(self, frame, video_height=220)

        actions = wx.BoxSizer(wx.HORIZONTAL)
        actions.Add(self.download_btn, 0, wx.RIGHT, 8)
        actions.Add(self.play_btn, 0, wx.RIGHT, 8)
        actions.Add(self.exact_btn, 0)

        sizer.Add(label, 0, wx.ALL, 8)
        sizer.Add(self.url_text, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(self.format_radio, 0, wx.ALL, 8)
        sizer.Add(actions, 0, wx.ALL, 8)
        sizer.Add(self.player, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.SetSizer(sizer)

    def focus_input(self):
        self.url_text.SetFocus()

    def shutdown(self):
        self.closing = True
        self.play_token = None
        self.player.shutdown()

    def on_play_url(self, event):
        if self.closing:
            return
        url = self.url_text.GetValue().strip()
        if not url:
            self.frame.announce("Enter a URL.")
            return
        if soulseek_backend.is_soulseek_uri(url):
            self.frame.announce(
                "Soulseek files cannot be played before downloading. "
                "Choose Download to add this link to the queue."
            )
            return
        if podcast_archiver.looks_like_podcast_url(url):
            self._open_podcast_archiver(url)
            return
        audio_only = self.format_radio.GetSelection() == 0
        token = self.play_token = object()
        self.play_btn.Disable()
        self.frame.announce("Preparing URL for playback...")
        threading.Thread(
            target=self._resolve_playback,
            args=(token, url, audio_only),
            daemon=True,
            name="blinddl-url-playback",
        ).start()

    def _resolve_playback(self, token, url, audio_only):
        try:
            location, title = preview.resolve_url(
                url, audio_only, self.frame.config)
        except Exception as exc:  # noqa: BLE001 - shown to the user
            wx.CallAfter(self._playback_failed, token, str(exc))
            return
        wx.CallAfter(self._playback_ready, token, location, title)

    def _playback_ready(self, token, location, title):
        if self.closing or token is not self.play_token:
            return
        self.play_btn.Enable()
        self.frame.play_media(self.player, location, title)

    def _playback_failed(self, token, error):
        if self.closing or token is not self.play_token:
            return
        self.play_btn.Enable()
        self.frame.announce("Could not play that URL.")
        wx.MessageBox(
            f"Could not play that URL:\n{error}", "blindDL",
            wx.OK | wx.ICON_ERROR, self,
        )

    def on_download(self, event):
        if self.closing or not self.download_btn.IsEnabled():
            return
        url = self.url_text.GetValue().strip()
        if not url:
            self.frame.announce("Enter a URL.")
            return
        direct = self.format_radio.GetSelection() == 2
        if not direct and podcast_archiver.looks_like_podcast_url(url):
            self._open_podcast_archiver(url)
            return
        audio_only = self.format_radio.GetSelection() == 0
        self.download_btn.Disable()
        self.frame.announce("Reading URL...")
        threading.Thread(target=self._inspect, args=(url, audio_only, direct),
                         daemon=True).start()

    def on_exact_stream(self, event):
        """Download one stream the user picks out of everything on offer."""
        if self.closing or not self.exact_btn.IsEnabled():
            return
        url = self.url_text.GetValue().strip()
        if not url:
            self.frame.announce("Enter a URL.")
            return
        self.exact_btn.Disable()
        self.frame.announce("Reading the streams this link offers...")
        threading.Thread(
            target=self._list_streams, args=(url,), daemon=True,
            name="blinddl-stream-list",
        ).start()

    def _list_streams(self, url):
        try:
            title, choices = ytdlp_backend.list_formats(
                url,
                cookies_from_browser=self.frame.config["cookies_from_browser"],
                cookies_file=self.frame.config.get("cookies_file"),
            )
        except Exception as exc:  # noqa: BLE001 - shown to the user
            wx.CallAfter(self._streams_failed, str(exc))
            return
        wx.CallAfter(self._streams_ready, url, title, choices)

    def _streams_failed(self, error):
        if self.closing:
            return
        self.exact_btn.Enable()
        self.frame.announce("Could not read the streams.")
        wx.MessageBox(
            f"Could not read the streams this link offers:\n{error}",
            "blindDL", wx.OK | wx.ICON_ERROR, self,
        )
        self.url_text.SetFocus()

    def _streams_ready(self, url, title, choices):
        if self.closing:
            return
        self.exact_btn.Enable()
        dialog = FormatDialog(self, title, choices)
        try:
            if dialog.ShowModal() != wx.ID_OK:
                self.frame.announce("Cancelled.")
                self.url_text.SetFocus()
                return
            choice = dialog.selected()
        finally:
            dialog.Destroy()
        if choice is None:
            self.frame.announce("No stream chosen.")
            return
        # The row names the stream, because the same link downloaded twice
        # in two different streams is two files sitting next to each other.
        added = self.frame.queue.add_ytdlp(
            url, f"{title} — {choice['short']}", audio_only=False,
            format_id=choice["format_id"])
        self.frame.announce(addition_summary([added], [title]))
        self.url_text.Clear()
        self.frame.show_downloads_tab()

    def _open_podcast_archiver(self, url):
        self.frame.announce("Opening podcast archive...")
        dialog = PodcastArchiverDialog(
            self.frame, initial_value=url, auto_start=True)
        try:
            dialog.ShowModal()
        finally:
            dialog.Destroy()

    def _inspect(self, url, audio_only, direct=False):
        if soulseek_backend.is_soulseek_uri(url):
            try:
                items, title = soulseek_backend.resolve_uri(
                    url, self.frame.config
                )
            except Exception as exc:  # noqa: BLE001 - shown to the user
                wx.CallAfter(self._inspect_failed, str(exc))
                return
            wx.CallAfter(self._inspect_done, items, title, True, "soulseek")
            return
        if lastshelf_backend.is_lastshelf_url(url):
            try:
                items, title = lastshelf_backend.resolve_uri(url)
            except Exception as exc:  # noqa: BLE001 - shown to the user
                wx.CallAfter(self._inspect_failed, str(exc))
                return
            wx.CallAfter(self._inspect_done, items, title, False, "torrent")
            return
        try:
            share = filehost_backend.inspect_url(url, direct=direct)
            if direct and share is None:
                raise ValueError("Enter an HTTP or HTTPS file URL.")
        except Exception as exc:  # noqa: BLE001 - shown to the user
            wx.CallAfter(self._inspect_failed, str(exc))
            return
        if share is not None:
            items, title = share
            wx.CallAfter(self._inspect_done, items, title, False, "filehost")
            return
        adult_error = None
        if adult_backend.is_supported_url(url):
            if not self.frame.config["adult_sites_enabled"]:
                wx.CallAfter(
                    self._inspect_failed,
                    "Adult sites are disabled. Enable them in Settings.",
                )
                return
            try:
                items, title = adult_backend.inspect_url(
                    url, config=self.frame.config)
                wx.CallAfter(self._inspect_done, items, title, False, "adult")
                return
            except Exception as exc:  # noqa: BLE001 - yt-dlp may still cope
                adult_error = str(exc)
        native_error = None
        if sideb_backend.is_deezer_url(url):
            # Public API first, then fall back to sideb for richer metadata.
            try:
                items, title = deezer_backend.extract_flat(
                    url, self.frame.config)
                wx.CallAfter(self._inspect_done, items, title, audio_only,
                             "deezer")
                return
            except Exception:  # noqa: BLE001 - sideb is the fallback
                pass
            try:
                items, title = sideb_backend.extract_flat(
                    url, self.frame.config)
                wx.CallAfter(self._inspect_done, items, title, audio_only,
                             "sideb")
                return
            except Exception as exc:  # noqa: BLE001 - yt-dlp may still cope
                native_error = f"Side B: {exc}"
        if applemusic_backend.is_apple_music_url(url):
            try:
                items, title = applemusic_backend.extract_flat(
                    url, self.frame.config)
                wx.CallAfter(self._inspect_done, items, title, True,
                             "applemusic")
                return
            except Exception as exc:
                native_error = f"Apple Music: {exc}"
        try:
            items, title = ytdlp_backend.extract_flat(
                url, cookies_from_browser=
                self.frame.config["cookies_from_browser"],
                cookies_file=self.frame.config.get("cookies_file"))
        except Exception as exc:  # noqa: BLE001 - shown to the user
            error = str(exc)
            if native_error:
                error = f"{native_error}\nyt-dlp: {error}"
            if adult_error:
                error = f"Adult API: {adult_error}\nyt-dlp: {error}"
            wx.CallAfter(self._inspect_failed, error)
            return
        wx.CallAfter(self._inspect_done, items, title, audio_only, "ytdlp")

    def _inspect_failed(self, error):
        if self.closing:
            return
        self.download_btn.Enable()
        self.frame.announce("Could not read URL.")
        wx.MessageBox(f"Could not read that URL:\n{error}", "blindDL",
                      wx.OK | wx.ICON_ERROR, self)
        self.url_text.SetFocus()

    def _inspect_done(self, items, title, audio_only, engine):
        if self.closing:
            return
        self.download_btn.Enable()
        if not items:
            self.frame.announce("No items found.")
            return
        all_items = items
        if len(items) > 1:
            if engine == "filehost":
                dialog = ItemPickerDialog(self, items, title, columns=(
                    ("File", 350, lambda row: row["title"]),
                    ("Folder", 200, lambda row: "/".join(row.get("folders", []))),
                    ("Size", 110, lambda row: ytdlp_backend.format_size(row["size"]) if "size" in row else ""),
                ))
            else:
                dialog = ItemPickerDialog(self, items, title)
            if dialog.ShowModal() != wx.ID_OK:
                dialog.Destroy()
                self.frame.announce("Cancelled.")
                self.url_text.SetFocus()
                return
            items = dialog.selected_items()
            dialog.Destroy()
            if not items:
                self.frame.announce("No items selected.")
                self.url_text.SetFocus()
                return
        # A URL that held more than one thing was a playlist, channel,
        # artist, album or archive item, and its files belong together in a
        # folder of its own rather than loose among every other download.
        # The folder is the collection's, even when only part of it was
        # picked. A single video keeps landing in the download folder.
        folder = title if len(all_items) > 1 else ""
        with self.frame.queue.batch_additions():
            added = []
            for item in items:
                if engine == "applemusic":
                    added.append(self.frame.queue.add_applemusic(
                        item["url"], item["title"], folder=folder
                    ))
                elif engine == "filehost":
                    added.append(self.frame.queue.add_filehost(item, folder))
                elif engine == "soulseek":
                    added.append(
                        self.frame.queue.add_soulseek(item, item["title"])
                    )
                elif engine == "torrent":
                    added.append(
                        self.frame.queue.add_torrent(item, item["title"])
                    )
                elif engine in ("sideb", "deezer"):
                    added.append(
                        self.frame.queue.add_sideb(item["url"], item["title"],
                                                   folder=folder)
                    )
                elif engine == "adult":
                    added.append(
                        self.frame.queue.add_adult(item, item["title"],
                                                   folder=folder)
                    )
                else:
                    added.append(self.frame.queue.add_ytdlp(
                        item["url"], item["title"], audio_only=audio_only,
                        folder=folder
                    ))
        self.frame.announce(
            addition_summary(added, [item["title"] for item in items])
        )
        self.url_text.Clear()
        self.frame.show_downloads_tab()

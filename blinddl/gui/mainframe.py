# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Main window: notebook tabs, menus, status bar, queue/subscription wiring."""

import logging
import os
import sys
import threading
import time

import wx

from .. import (
    APP_NAME,
    associations,
    soulseek_backend,
    speech,
    torrent_backend,
    torrent_engine,
    updater,
)
from ..config import Config
from ..downloader import DownloadQueue, STATUS_DONE, STATUS_ERROR
from ..runtime import open_folder, open_or_announce
from ..saved_queue import SavedQueue
from .. import subscriptions
from ..subscriptions import SubscriptionStore
from .chat_panel import ChatPanel
from .downloads_panel import DownloadsPanel
from .feeds_dialog import FeedsDialog
from .friends_panel import FriendsPanel
from .library_panel import LibraryPanel
from .media_player import SLEEP_CHOICES
from .messages_panel import MessagesPanel
from .notebook import Notebook
from .podcast_archiver_dialog import PodcastArchiverDialog
from .queue_panel import QueuePanel
from .search_panel import SearchPanel
from .settings_dialog import SettingsDialog
from .soulseek_user_dialog import UserBrowserDialog, UserProfileDialog
from .sounds import DownloadSounds
from .sources_dialog import SourcesDialog
from .subs_panel import SubsPanel
from . import textsize
from .tools_dialog import ExternalToolsDialog
from .tools_dialog import finished_text as tools_dialog_result
from .tray import TrayIcon, app_icon
from .update_dialog import UpdateDialog
from .url_panel import UrlPanel
from .uploads_panel import UploadsPanel
from .. import global_hotkey

# How often the update clock is looked at, rather than setting one timer for
# the whole interval: blindDL lives in the tray for days at a time, and a
# timer that long stops being accurate the first time the machine sleeps.
UPDATE_TICK_MS = 30 * 60 * 1000
# How often a downloaded update looks to see whether the queue has gone
# quiet enough for blindDL to restart into it.
UPDATE_IDLE_TICK_MS = 60 * 1000
# How long the finished rows wait before they are cleared away. An album
# finishes in a burst, and clearing writes the queue file and rebuilds both
# lists; long enough to catch the burst, short enough not to be noticed.
AUTO_CLEAR_DELAY_MS = 250

# The running transfers come before the list of things not started yet: a
# download queue is where results wait until they are wanted, so it is
# visited far less often than the two tabs that say what is happening now.
TAB_URL = 0
TAB_SEARCH = 1
TAB_DOWNLOADS = 2
TAB_UPLOADS = 3
TAB_QUEUE = 4
TAB_LIBRARY = 5
TAB_SUBS = 6


class MainFrame(wx.Frame):
    def __init__(self):
        super().__init__(None, title=APP_NAME, size=(950, 650))
        self.SetIcon(app_icon(32))

        self._closing = False
        self._background_started = False
        # Windows can focus a notebook's tab while the top-level window is
        # inactive. Remember the actual child control separately so Alt+Tab,
        # Windows+M, and a tray round-trip return to the exact place the user
        # was reading rather than to the tab label.
        self._last_child_focus = None
        # Set when the user asks to leave outright -- File > Exit or the
        # tray's own Exit -- so that path is never turned into a hide.
        self._quitting = False
        self.tray = None
        self.config = Config()
        # Read here so the window and its menus agree from the first
        # keypress; applied once there are windows to apply it to.
        self._text_scale = textsize.scale_for(self.config)
        if self.config["start_maximized"]:
            self.Maximize(True)
        # Restored rows must exist before the panels are built, but workers
        # wait until those panels can safely receive their first update.
        self.queue = DownloadQueue(
            self.config, self._queue_notify, start_workers=False
        )
        self.subs = SubscriptionStore(self.config, self.queue, notify=self._subs_notify)
        # What was found and kept rather than downloaded there and then. The
        # Download queue tab reads it; the Search tab adds to it.
        self.saved = SavedQueue()
        self._last_counts = None
        self.chat_panel = None
        self.messages_panel = None
        self.friends_panel = None
        # Players that belong to a dialog rather than a tab. They join the
        # rule that only one thing plays at a time for as long as the dialog
        # that owns them is open.
        self._extra_players = []
        # The chime that says a download finished, and the one that says it
        # did not. Built before the panels, because a restored queue can
        # start finishing things as soon as the workers do.
        self.sounds = DownloadSounds(self.config)
        # Update checking: one repeating clock, one worker at a time, and a
        # verified package waiting for the queue to go quiet.
        self._update_timer = None
        self._update_idle_timer = None
        self._update_checking = False
        self._pending_update = None
        self._pending_update_announced = False
        # The first-run window for VLC, FFmpeg, Deno and Node. One at a time.
        self._tools_dialog = None

        self._build_ui()
        textsize.apply(self, self._text_scale)
        # Dialogs are fitted as they open, including any written later.
        textsize.install()
        self.downloads_panel.refresh_all()
        self._build_menus()
        self._bind_shortcuts()
        soulseek_backend.add_listener(self._queue_soulseek_event)

        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_ICONIZE, self.on_iconize)
        self.Bind(wx.EVT_CHILD_FOCUS, self.on_child_focus)
        self.Bind(wx.EVT_ACTIVATE, self.on_window_activate)
        self._apply_tray_setting()
        self._hotkey_window = None
        self._apply_hotkey_setting()
        # MainFrame is constructed before __main__ can show it. Defer all
        # background services briefly so Windows can paint a responsive window
        # before Soulseek loads a large share index.
        self._background_start_timer = wx.CallLater(
            250, self._start_background_services
        )

    def _start_background_services(self):
        """Start persistent work after the first window has been presented."""
        if self._closing or self._background_started:
            return
        self._background_started = True
        self.queue.start()
        self.subs.start()
        threading.Thread(
            target=self._external_dependencies_worker,
            daemon=True,
            name="blinddl-external-tools",
        ).start()
        threading.Thread(
            target=self._housekeeping_worker,
            daemon=True,
            name="blinddl-housekeeping",
        ).start()
        self._start_update_checks()
        if self.config["soulseek_enabled"]:
            self._apply_soulseek_setting()
        # Behind the first-run tools window, which has the stronger claim on
        # a new install's attention: that one is about blindDL working at
        # all, this one is about it being convenient.
        self._assoc_prompt_timer = wx.CallLater(
            1500, self._maybe_offer_torrent_associations)

    def _maybe_offer_torrent_associations(self):
        """Offer to open torrent files and magnet links. Asked once.

        The checkbox is ticked when the question appears, so the ordinary
        way of answering -- read it, pick Yes or No, press Enter -- settles
        it for good. Unticking it is a deliberate act meaning "ask me again",
        which is the right way round for a question nobody wants twice.
        """
        if self._closing or not associations.supported():
            return
        if self.config["torrent_assoc_prompted"]:
            return
        if associations.is_registered():
            # Already the handler, so there is nothing to ask. Recorded as
            # asked so that unregistering later does not bring the question
            # back unprompted.
            self.config["torrent_assoc_prompted"] = True
            self.config.save()
            return
        dialog = wx.RichMessageDialog(
            self,
            "Open torrent files and magnet links with blindDL?\n\n"
            "Torrents you open from a browser or a file manager would be "
            "added straight to the Downloads tab. You can change this later "
            "in Settings, Torrents.",
            "blindDL",
            wx.YES_NO | wx.ICON_QUESTION,
        )
        dialog.ShowCheckBox("&Don't ask again", checked=True)
        answer = dialog.ShowModal()
        remember = dialog.IsCheckBoxChecked()
        dialog.Destroy()
        if remember:
            self.config["torrent_assoc_prompted"] = True
            self.config.save()
        if answer == wx.ID_YES:
            self.register_torrent_associations()

    def register_torrent_associations(self):
        """Claim torrents and magnets, and say plainly what happened."""
        if associations.register():
            self.announce("blindDL now opens torrent files and magnet links.")
            return True
        # The entries are written; what could not be confirmed is blindDL
        # being the default, which on Windows only the user can grant.
        self.announce("blindDL is now offered for torrents and magnet links.")
        wx.MessageBox(
            "blindDL is now listed as a program that opens torrent files "
            "and magnet links.\n\n"
            "Windows only lets you choose the default yourself. To finish, "
            "open Settings, Apps, Default apps, search for blindDL, and set "
            "it for .torrent files and magnet links.",
            "blindDL", wx.OK | wx.ICON_INFORMATION, self)
        return False

    # -- UI construction -----------------------------------------------------

    def _build_ui(self):
        self.notebook = Notebook(self)
        self.url_panel = UrlPanel(self.notebook, self)
        self.search_panel = SearchPanel(self.notebook, self)
        self.queue_panel = QueuePanel(self.notebook, self)
        self.downloads_panel = DownloadsPanel(self.notebook, self)
        self.uploads_panel = UploadsPanel(self.notebook, self)
        self.library_panel = LibraryPanel(self.notebook, self)
        self.subs_panel = SubsPanel(self.notebook, self)
        self.notebook.AddPage(self.url_panel, "URL")
        self.notebook.AddPage(self.search_panel, "Search")
        self.notebook.AddPage(self.downloads_panel, "Downloads")
        self.notebook.AddPage(self.uploads_panel, "Uploads")
        self.notebook.AddPage(self.queue_panel, "Download queue")
        self.notebook.AddPage(self.library_panel, "Library")
        self.notebook.AddPage(self.subs_panel, "Subscriptions")
        # Three fields, so a screen reader can be asked for one of them:
        # what just happened, how the download queue stands, and how far
        # into the current track playback has got.
        self.CreateStatusBar(3)
        self.SetStatusWidths([-3, -1, -2])
        self._sync_soulseek_tabs()
        self.notebook.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self.on_tab_changed)

        self.announce("Ready.")

    def _build_menus(self):
        file_menu = wx.Menu()
        file_menu.Append(wx.ID_OPEN, "&Open downloads\tCtrl+O")
        file_menu.Append(wx.ID_PREFERENCES, "&Settings...\tCtrl+,")
        file_menu.AppendSeparator()
        # Deliberately not labelled Alt+F4: wx would turn that into a menu
        # accelerator, and the accelerator table is searched before Windows'
        # own close handling. Alt+F4 would then quit outright instead of
        # closing the window, which is the gesture that hides to the tray.
        file_menu.Append(wx.ID_EXIT, "E&xit\tCtrl+Q")

        tools_menu = wx.Menu()
        self.ID_SOURCES = wx.NewIdRef()
        tools_menu.Append(self.ID_SOURCES, "Search &sites...\tCtrl+Shift+S")
        self.ID_FEEDS = wx.NewIdRef()
        tools_menu.Append(self.ID_FEEDS, "My torrent &indexers...")
        tools_menu.AppendSeparator()
        self.ID_ADD_SUB = wx.NewIdRef()
        tools_menu.Append(self.ID_ADD_SUB, "&Add subscription...")
        self.ID_CHECK_SUBS = wx.NewIdRef()
        tools_menu.Append(self.ID_CHECK_SUBS, "Check &subscriptions\tCtrl+Shift+C")
        tools_menu.AppendSeparator()
        self.ID_PODCAST_ARCHIVER = wx.NewIdRef()
        tools_menu.Append(
            self.ID_PODCAST_ARCHIVER, "Podcast &archiver...\tCtrl+Shift+P")

        # Text size belongs to the window's view of itself rather than to
        # the media it fetches, and it is the one setting a low-vision user
        # changes far more often than any other.
        view_menu = wx.Menu()
        self.ID_TEXT_BIGGER = wx.NewIdRef()
        view_menu.Append(self.ID_TEXT_BIGGER, "&Bigger text\tCtrl++")
        self.ID_TEXT_SMALLER = wx.NewIdRef()
        view_menu.Append(self.ID_TEXT_SMALLER, "&Smaller text\tCtrl+-")
        self.ID_TEXT_NORMAL = wx.NewIdRef()
        view_menu.Append(self.ID_TEXT_NORMAL, "&Normal text\tCtrl+Shift+N")

        # The player belongs to whichever tab is in front, and finding its
        # buttons means leaving the list you are reading. These act on it
        # from anywhere, which is what playing or pausing by keyboard is
        # meant to mean.
        playback_menu = wx.Menu()
        self.ID_PLAY_PAUSE = wx.NewIdRef()
        playback_menu.Append(self.ID_PLAY_PAUSE, "&Play or pause\tCtrl+P")
        self.ID_STOP_PLAYBACK = wx.NewIdRef()
        playback_menu.Append(self.ID_STOP_PLAYBACK, "&Stop")
        playback_menu.AppendSeparator()
        sleep_menu = wx.Menu()
        self.ID_SLEEP_OFF = wx.NewIdRef()
        sleep_menu.Append(self.ID_SLEEP_OFF, "&Off")
        self._sleep_menu_items = []
        for minutes, label in SLEEP_CHOICES:
            item_id = wx.NewIdRef()
            self._sleep_menu_items.append((minutes, item_id))
            sleep_menu.Append(item_id, label)
        playback_menu.AppendSubMenu(sleep_menu, "Sleep &timer")

        # Checking for updates is about blindDL itself rather than about the
        # media it fetches, which is what everything left in Tools is, so it
        # sits with About under Help where an application usually keeps it.
        help_menu = wx.Menu()
        self.ID_UPDATE = wx.NewIdRef()
        help_menu.Append(self.ID_UPDATE, "Check for &updates...\tCtrl+U")
        self.ID_REPORT_ISSUE = wx.NewIdRef()
        help_menu.Append(
            self.ID_REPORT_ISSUE,
            "Report an &issue on GitHub...",
            "Describe a problem or an idea, then send it as a GitHub issue",
        )
        help_menu.AppendSeparator()
        help_menu.Append(wx.ID_ABOUT, "&About blindDL")

        menubar = wx.MenuBar()
        menubar.Append(file_menu, "&File")
        menubar.Append(tools_menu, "&Tools")
        menubar.Append(view_menu, "&View")
        menubar.Append(playback_menu, "&Playback")
        menubar.Append(help_menu, "&Help")
        self.SetMenuBar(menubar)

        self.Bind(wx.EVT_MENU, self.on_open_folder, id=wx.ID_OPEN)
        self.Bind(wx.EVT_MENU, self.on_settings, id=wx.ID_PREFERENCES)
        self.Bind(wx.EVT_MENU, self.on_exit, id=wx.ID_EXIT)
        self.Bind(wx.EVT_MENU, self.on_choose_sources, id=self.ID_SOURCES)
        self.Bind(wx.EVT_MENU, self.on_edit_feeds, id=self.ID_FEEDS)
        self.Bind(wx.EVT_MENU, self.on_add_subscription, id=self.ID_ADD_SUB)
        self.Bind(wx.EVT_MENU, self.on_check_updates, id=self.ID_UPDATE)
        self.Bind(wx.EVT_MENU, self.on_check_subs, id=self.ID_CHECK_SUBS)
        self.Bind(
            wx.EVT_MENU, self.on_podcast_archiver,
            id=self.ID_PODCAST_ARCHIVER)
        self.Bind(wx.EVT_MENU, self.on_play_pause_menu, id=self.ID_PLAY_PAUSE)
        self.Bind(wx.EVT_MENU, self.on_stop_playback, id=self.ID_STOP_PLAYBACK)
        self.Bind(wx.EVT_MENU, self.on_text_bigger, id=self.ID_TEXT_BIGGER)
        self.Bind(wx.EVT_MENU, self.on_text_smaller, id=self.ID_TEXT_SMALLER)
        self.Bind(wx.EVT_MENU, self.on_text_normal, id=self.ID_TEXT_NORMAL)
        self.Bind(
            wx.EVT_MENU, lambda event: self.on_sleep_timer(0),
            id=self.ID_SLEEP_OFF)
        for minutes, item_id in self._sleep_menu_items:
            self.Bind(
                wx.EVT_MENU,
                lambda event, value=minutes: self.on_sleep_timer(value),
                id=item_id,
            )
        self.Bind(wx.EVT_MENU, self.on_about, id=wx.ID_ABOUT)
        self.Bind(wx.EVT_MENU, self.on_report_issue, id=self.ID_REPORT_ISSUE)

    def _bind_shortcuts(self):
        # Ctrl+1 through Ctrl+7 are the seven tabs that are always there, in
        # the order they appear; Ctrl+8, Ctrl+9 and Ctrl+0 are the Soulseek
        # tabs that only exist when Soulseek does.
        fixed_tabs = 7
        ids = [wx.NewIdRef() for _ in range(fixed_tabs + 5)]
        keys = [str(number) for number in range(1, fixed_tabs + 3)]
        entries = [
            (wx.ACCEL_CTRL, ord(key), ids[index])
            for index, key in enumerate(keys)
        ]
        entries.append((wx.ACCEL_CTRL, ord("F"), ids[fixed_tabs + 2]))
        entries.append((wx.ACCEL_CTRL, ord("L"), ids[fixed_tabs + 3]))
        entries.append((wx.ACCEL_CTRL, ord("0"), ids[fixed_tabs + 4]))
        # Ctrl+Plus is Ctrl+Shift+Equals on most keyboards, so the key next
        # to it and the keypad's own plus mean the same thing: nobody should
        # have to work out which of the two they have.
        entries.append((wx.ACCEL_CTRL, ord("="), self.ID_TEXT_BIGGER))
        entries.append((wx.ACCEL_CTRL, wx.WXK_NUMPAD_ADD, self.ID_TEXT_BIGGER))
        entries.append(
            (wx.ACCEL_CTRL, wx.WXK_NUMPAD_SUBTRACT, self.ID_TEXT_SMALLER))
        # More results is the Search tab's own button; the key is for the
        # same reason as Ctrl+F, which is that the results list has focus
        # and the mouse is not what anybody here is reaching for.
        self.ID_MORE_RESULTS = wx.NewIdRef()
        entries.append(
            (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("M"), self.ID_MORE_RESULTS))
        self.SetAcceleratorTable(
            wx.AcceleratorTable([wx.AcceleratorEntry(*e) for e in entries])
        )
        for tab, bind_id in enumerate(ids[:fixed_tabs]):
            self.Bind(wx.EVT_MENU, lambda e, t=tab: self.show_tab(t), id=bind_id)
        self.Bind(
            wx.EVT_MENU,
            lambda event: self._show_optional_tab(self.chat_panel, "Chat"),
            id=ids[fixed_tabs],
        )
        self.Bind(
            wx.EVT_MENU,
            lambda event: self._show_optional_tab(self.messages_panel, "Messages"),
            id=ids[fixed_tabs + 1],
        )
        self.Bind(
            wx.EVT_MENU,
            lambda event: self._show_optional_tab(self.friends_panel, "Friends"),
            id=ids[fixed_tabs + 4],
        )
        self.Bind(
            wx.EVT_MENU, lambda e: self._focus_search(), id=ids[fixed_tabs + 2])
        self.Bind(
            wx.EVT_MENU, lambda e: self._focus_url(), id=ids[fixed_tabs + 3])
        self.Bind(
            wx.EVT_MENU,
            lambda e: self.search_panel.on_more_results(),
            id=self.ID_MORE_RESULTS,
        )

    # -- helpers used by panels ----------------------------------------------

    def announce(self, message, speak=True):
        """Say a message and leave it on the status bar.

        The status bar is still written either way, so NVDA+End reads the
        last thing that happened as it always did. Speaking it as well is
        what makes a finished search or a failed download arrive on its own
        instead of having to be checked for; Settings, Window turns that off
        for anyone who would rather it did not. Repeats are not spoken twice
        -- a status tick with nothing new to say rewrites the same sentence.
        """
        if self._closing:
            return
        self.SetStatusText(message, 0)
        if speak and self.config["speak_status"]:
            speech.announce(message)

    def set_playback_status(self, text):
        """Show how far the playing track has got, on its own status field.

        Called about once a second by whichever player is running, so it is
        never spoken: it is written for NVDA's read-status-bar command, and
        speaking it would talk over everything else.
        """
        if self._closing:
            return
        self.SetStatusText(text or "", 2)

    def show_tab(self, index):
        self.notebook.SetSelection(index)
        panel = self.notebook.GetPage(index)
        if hasattr(panel, "focus_input"):
            panel.focus_input()
        elif hasattr(panel, "list"):
            panel.list.SetFocus()

    def _is_restorable_child_focus(self, window):
        """Whether *window* is a live control owned by this frame.

        The notebook itself is deliberately excluded: that is the transient
        focus Windows assigns on reactivation and the state this code exists
        to avoid restoring.
        """
        if window is None or window is self or window is self.notebook:
            return False
        try:
            return (
                wx.GetTopLevelParent(window) is self
                and not window.IsBeingDeleted()
            )
        except (AttributeError, RuntimeError):
            return False

    def on_child_focus(self, event):
        """Remember the last meaningful control focused inside the window."""
        window = event.GetWindow()
        if self._is_restorable_child_focus(window):
            self._last_child_focus = window
        event.Skip()

    def on_window_activate(self, event):
        """Restore child focus after Windows reactivates the application."""
        if event.GetActive():
            wx.CallAfter(self._restore_last_child_focus, True)
        else:
            # Capture before Windows replaces the child's focus with the
            # notebook tab. EVT_CHILD_FOCUS keeps this current on platforms
            # where the activation event arrives after focus already moved.
            window = wx.Window.FindFocus()
            if self._is_restorable_child_focus(window):
                self._last_child_focus = window
        event.Skip()

    def _restore_last_child_focus(self, fallback=False):
        """Focus the remembered control, optionally falling back to its page."""
        if self._closing:
            return False
        target = self._last_child_focus
        if self._is_restorable_child_focus(target):
            try:
                if target.IsShownOnScreen() and target.IsEnabled():
                    target.SetFocus()
                    return True
            except (AttributeError, RuntimeError):
                pass
        if fallback:
            page = self.notebook.GetSelection()
            if page != wx.NOT_FOUND:
                self.show_tab(page)
        return False

    def show_downloads_tab(self):
        self.show_tab(TAB_DOWNLOADS)

    def open_torrent_link(self, link):
        """Queue a magnet or torrent file blindDL was asked to open.

        Reached from a file manager, a browser, or a second launch handing
        it over. The Downloads tab is shown and the row announced, because
        the user did this from outside blindDL and needs telling that it
        landed somewhere rather than being left to go and look.
        """
        if self._closing:
            return
        try:
            item = torrent_backend.item_from_link(link)
        except Exception as exc:  # noqa: BLE001 - said, not raised
            self.announce(f"Could not open that torrent: {exc}")
            wx.MessageBox(f"Could not open that torrent:\n{exc}", "blindDL",
                          wx.OK | wx.ICON_ERROR, self)
            return
        title = item.get("title") or "Torrent"
        self.queue.add_torrent(item, title)
        self.show_downloads_tab()
        self.announce(f"Added to downloads: {title}")

    def _show_optional_tab(self, panel, name):
        if panel is None:
            self.announce(f"{name} is available when Soulseek is enabled in Settings.")
            return
        for index in range(self.notebook.GetPageCount()):
            if self.notebook.GetPage(index) is panel:
                self.show_tab(index)
                return

    def open_soulseek_user(self, username=""):
        dialog = UserBrowserDialog(self, self, username)
        dialog.ShowModal()
        if dialog:
            dialog.Destroy()

    def follow(self, text, kind, download_existing=False):
        """Start following something named elsewhere in the app.

        The Search page and the Soulseek browser both have the thing on
        screen already, so following it should not mean typing its name
        into a dialog again. Nothing changes tabs: the subscription is made
        where the user is, and the Subscriptions tab is there when wanted.
        """
        self.subs_panel.follow(text, kind, download_existing)

    def follow_soulseek_user(self, username):
        username = str(username or "").strip()
        if not username:
            self.announce("Enter a Soulseek username.")
            return
        self.follow(username, subscriptions.KIND_USER)

    def message_soulseek_user(self, username):
        username = str(username or "").strip()
        if not username or self.messages_panel is None:
            self.announce("Enter a Soulseek username, and enable Soulseek if needed.")
            return
        self._show_optional_tab(self.messages_panel, "Messages")
        self.messages_panel.set_recipient(username)
        self.messages_panel.message_text.SetFocus()
        self.announce(f"Message recipient: {username}.")

    def set_soulseek_recipient(self, username):
        """Address the Messages tab at *username* without moving focus."""
        if self.messages_panel is not None:
            self.messages_panel.set_recipient(username)

    def _user_action(self, action, username, finished, thread_name):
        username = str(username or "").strip()
        if not username:
            self.announce("Enter a Soulseek username.")
            return

        def worker():
            try:
                result = action(username, self.config)
            except Exception as exc:  # noqa: BLE001 - presented to the user
                wx.CallAfter(self.announce, f"Soulseek user action failed: {exc}")
                return
            wx.CallAfter(finished, username, result)

        threading.Thread(target=worker, daemon=True, name=thread_name).start()

    def add_soulseek_friend(self, username):
        self._user_action(
            soulseek_backend.add_friend,
            username,
            self._friend_added,
            "blinddl-soulseek-add-friend",
        )

    def _friend_added(self, username, friends):
        if self._closing:
            return
        saved = list(self.config.get("soulseek_friends", []) or [])
        if username.casefold() not in {value.casefold() for value in saved}:
            saved.append(username)
            self.config["soulseek_friends"] = saved
            self.config.save()
        if self.friends_panel is not None:
            self.friends_panel._show_friends(friends)
        self.announce(f"Added Soulseek friend {username}.")

    def give_soulseek_free_slot(self, username):
        self._user_action(
            soulseek_backend.give_free_slot,
            username,
            self._free_slot_added,
            "blinddl-soulseek-free-slot",
        )

    def _free_slot_added(self, username, priority_users):
        if self._closing:
            return
        self.config["soulseek_priority_users"] = list(priority_users)
        self.config.save()
        self.announce(f"Gave {username} Soulseek upload priority for a free slot.")

    def view_soulseek_profile(self, username):
        self.announce(f"Loading Soulseek profile for {username}...")
        self._user_action(
            soulseek_backend.user_profile,
            username,
            self._profile_loaded,
            "blinddl-soulseek-user-profile",
        )

    def _profile_loaded(self, username, profile):
        if self._closing:
            return
        dialog = UserProfileDialog(self, profile)
        dialog.ShowModal()
        dialog.Destroy()

    def _sync_soulseek_tabs(self):
        enabled = bool(self.config["soulseek_enabled"])
        if enabled and self.chat_panel is None:
            self.chat_panel = ChatPanel(self.notebook, self)
            self.messages_panel = MessagesPanel(self.notebook, self)
            self.friends_panel = FriendsPanel(self.notebook, self)
            self.notebook.AddPage(self.chat_panel, "Chat")
            self.notebook.AddPage(self.messages_panel, "Messages")
            self.notebook.AddPage(self.friends_panel, "Friends")
            return
        if enabled:
            return
        for attribute in ("messages_panel", "chat_panel", "friends_panel"):
            panel = getattr(self, attribute)
            if panel is None:
                continue
            panel.shutdown()
            for index in range(self.notebook.GetPageCount()):
                if self.notebook.GetPage(index) is panel:
                    self.notebook.RemovePage(index)
                    break
            panel.Destroy()
            setattr(self, attribute, None)

    def register_player(self, player):
        """Take a dialog's player into the one-at-a-time rule while it lives."""
        if player not in self._extra_players:
            self._extra_players.append(player)

    def unregister_player(self, player):
        """Drop a dialog's player again once the dialog has been destroyed."""
        if player in self._extra_players:
            self._extra_players.remove(player)

    def _players(self):
        """Every player that could be sounding right now."""
        return [
            self.url_panel.player,
            self.search_panel.player,
            self.library_panel.player,
            self.queue_panel.player,
            *self._extra_players,
        ]

    def play_media(self, player, location, title):
        """Start one player and stop any other tab's active playback."""
        for other in self._players():
            if other is not player:
                other.stop(silent=True)
        player.load(location, title)

    def on_tab_changed(self, event):
        if event.GetSelection() == TAB_LIBRARY:
            self.library_panel.refresh(announce=False)
        elif event.GetSelection() == TAB_QUEUE:
            self.queue_panel.refresh(announce=False)
        event.Skip()

    def _focus_search(self):
        self.notebook.SetSelection(TAB_SEARCH)
        self.search_panel.focus_input()

    def _focus_url(self):
        self.notebook.SetSelection(TAB_URL)
        self.url_panel.focus_input()

    # -- queue / subscription notifications (from worker threads) -------------

    def _queue_notify(self, item):
        if self._closing:
            return
        wx.CallAfter(self._on_item_update, item)

    def _on_item_update(self, item):
        if self._closing:
            return
        # The finish (or failure) is announced first, before any list or
        # library work. Moving a row into the finished section rebuilds
        # both lists row by row, and refreshing the Library rescans it from
        # disk; with either done first, the status bar -- the one thing
        # that says the download ended -- waited on all of it, and the
        # "Finished" message arrived long after the download itself had.
        refresh_library = False
        if item.status == STATUS_DONE and item.resumed_seed:
            item.resumed_seed = False
        elif item.status == STATUS_DONE:
            refresh_library = (
                self.notebook.GetSelection() == TAB_LIBRARY)
            self.announce(f"Finished: {item.title}")
            self.sounds.report(failed=False)
        elif item.status == STATUS_ERROR:
            self.announce(f"Download failed: {item.title}. {item.error}")
            self.sounds.report(failed=True)
        # A notification can arrive after its row was removed; drawing it then
        # would put back a row that no command can act on.
        if self.queue._find(item.id) is not None:
            self.downloads_panel.update_item(item)
        if (item.status == STATUS_DONE and not item.seeding
                and self.config["auto_clear_finished"]):
            # Only the clean finishes go. A failed or cancelled download
            # keeps its row so the error stays readable. An album finishes
            # as a burst, and each clear-out rewrites the whole queue file,
            # waits for the disk, and rebuilds both lists row by row -- so
            # the burst is collapsed into one pass. What is spoken about the
            # download was said above, at once, either way.
            self._schedule_auto_clear()
        counts = self.queue.counts()
        if counts != self._last_counts:
            self._last_counts = counts
            active, queued, done, failed = counts
            self.SetStatusText(
                f"{active} active, {queued} queued, {done} done, "
                f"{failed} failed/cancelled",
                1,
            )
        if refresh_library:
            self.library_panel.refresh(announce=False)

    def _subs_notify(self, message):
        if self._closing:
            return
        wx.CallAfter(self.announce, message)
        wx.CallAfter(self._refresh_subscriptions)

    def _queue_soulseek_event(self, event):
        if not self._closing:
            wx.CallAfter(self._on_soulseek_event, event)

    def _on_soulseek_event(self, event):
        if self._closing:
            return
        if self.chat_panel is not None:
            self.chat_panel.handle_soulseek_event(event)
        if self.messages_panel is not None:
            self.messages_panel.handle_soulseek_event(event)
        if self.friends_panel is not None:
            self.friends_panel.handle_soulseek_event(event)
        self.uploads_panel.handle_soulseek_event(event)
        message = event.get("message", {})
        if event.get("type") == "private_message" and not message.get("outgoing"):
            self.announce(f"Private Soulseek message from {message.get('user', '')}.")
        elif event.get("type") == "room_message" and not message.get("outgoing"):
            self.announce(
                f"Soulseek room message from {message.get('user', '')} "
                f"in {message.get('room', '')}."
            )

    def _refresh_subscriptions(self):
        """Refresh only while the native subscription controls still exist."""
        if self._closing:
            return
        self.subs_panel.refresh()

    # -- menu handlers ---------------------------------------------------------

    def on_open_folder(self, event):
        path = self.config["download_dir"]

        def make_and_open(folder):
            os.makedirs(folder, exist_ok=True)
            open_folder(folder)

        open_or_announce(make_and_open, path, self.announce)

    # -- the Playback menu -----------------------------------------------------

    def _playback_player(self):
        """The player a Playback menu item should act on.

        Sounding wins: only one player plays at a time, so that is always
        the one being listened to. Then the tab in front, then any player
        that still has something loaded in it -- which is what makes Stop
        work on a track the user paused a moment ago.
        """
        players = self._players()
        for player in players:
            if player.is_playing():
                return player
        page_player = getattr(self.notebook.GetCurrentPage(), "player", None)
        if page_player is not None and page_player.has_media():
            return page_player
        for player in players:
            if player.has_media():
                return player
        return page_player

    def on_play_pause_menu(self, event=None):
        player = self._playback_player()
        if player is None:
            self.announce("There is nothing to play yet.")
            return
        player.on_play_pause(None)

    def on_stop_playback(self, event=None):
        player = self._playback_player()
        if player is None or not player.has_media():
            self.announce("Nothing is playing.")
            return
        player.stop()

    def on_sleep_timer(self, minutes):
        player = self._playback_player()
        if player is None:
            self.announce("There is nothing to play yet.")
            return
        player.set_sleep_timer(minutes)

    # -- the View menu ---------------------------------------------------------

    def on_text_bigger(self, event=None):
        self._set_text_scale(textsize.next_step(self._text_scale, 1))

    def on_text_smaller(self, event=None):
        self._set_text_scale(textsize.next_step(self._text_scale, -1))

    def on_text_normal(self, event=None):
        self._set_text_scale(textsize.DEFAULT)

    def _set_text_scale(self, scale):
        """Resize every window blindDL has open, and remember it.

        Every window rather than the one in front: someone who needs the
        text larger needs it larger in the player's labels and in the
        dialog they are about to open as well as in the list they are
        reading now.
        """
        scale = textsize.nearest_step(scale)
        self._text_scale = scale
        self.config["text_scale"] = scale
        self.config.save()
        textsize.apply_everywhere(scale)
        self.announce(f"Text size: {textsize.describe(scale)}.")

    def on_settings(self, event):
        auto_update_was_enabled = bool(self.config["auto_update"])
        dialog = SettingsDialog(self, self.config)
        if dialog.ShowModal() == wx.ID_OK:
            dialog.apply()
            self._sync_soulseek_tabs()
            self.search_panel.refresh_engine_choices()
            self.library_panel.refresh(announce=False)
            self.queue.set_concurrency(self.config["max_concurrent"])
            self.subs.wake()
            self._apply_tray_setting()
            self._apply_hotkey_setting()
            self._apply_torrent_setting()
            self._apply_soulseek_setting()
            self.announce("Settings saved.")
            if self.config["auto_update"] and not auto_update_was_enabled:
                self._maybe_auto_update(force=True)
        dialog.Destroy()

    def _apply_torrent_setting(self):
        """Follow up on the torrent engine setting once Settings is closed.

        Releases contain libtorrent. Source checkouts can still add it on
        demand, which keeps contributor setup flexible.
        """
        if not self.config["torrent_engine"]:
            return
        if torrent_engine.available():
            # Rate limits, seeding limits and the rest reach a session that
            # is already running; a new one picks them up when it starts.
            if torrent_engine.running():
                torrent_engine.engine(self.config)
            return
        if getattr(sys, "frozen", False):
            self.config["torrent_engine"] = False
            self.config.save()
            self._report_engine_failure()
            return
        answer = wx.MessageBox(
            "Downloading torrents in blindDL needs the libtorrent package, "
            "which is not installed yet.\n\nInstall it now? It is a few "
            "megabytes and takes about a minute.",
            "Install libtorrent",
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if answer != wx.YES:
            self.config["torrent_engine"] = False
            self.config.save()
            self.announce("Left off. Torrents will keep opening in your own client.")
            return
        self.announce("Installing libtorrent; this takes about a minute...")
        threading.Thread(
            target=self._install_torrent_engine, daemon=True, name="blinddl-libtorrent"
        ).start()

    def _install_torrent_engine(self):
        ok = torrent_engine.install()
        if ok:
            wx.CallAfter(
                self.announce,
                "libtorrent installed. blindDL now downloads torrents itself.",
            )
            return
        self.config["torrent_engine"] = False
        self.config.save()
        wx.CallAfter(self._report_engine_failure)

    def _report_engine_failure(self):
        if self._closing:
            return
        self.announce("libtorrent could not be installed.")
        wx.MessageBox(
            torrent_engine.install_hint(),
            "Install libtorrent",
            wx.OK | wx.ICON_INFORMATION,
            self,
        )

    def _apply_soulseek_setting(self):
        """Connect, reconnect, or stop the optional persistent peer client."""
        threading.Thread(
            target=self._configure_soulseek,
            daemon=True,
            name="blinddl-soulseek-configure",
        ).start()

    def _configure_soulseek(self):
        try:
            soulseek_backend.configure(self.config)
        except Exception as exc:  # noqa: BLE001 - shown on the status bar
            if not self._closing:
                wx.CallAfter(self.announce, f"Soulseek unavailable: {exc}")
            return
        if self.config["soulseek_enabled"] and not self._closing:
            wx.CallAfter(
                self.announce,
                "Soulseek connected; shared folders are being indexed.",
            )

    def on_choose_sources(self, event=None):
        dialog = SourcesDialog(self, self.config)
        if dialog.ShowModal() == wx.ID_OK:
            dialog.apply()
            self.announce(dialog.summary())
        dialog.Destroy()

    def on_edit_feeds(self, event=None):
        dialog = FeedsDialog(self, self.config)
        if dialog.ShowModal() == wx.ID_OK:
            dialog.apply()
            self.announce(dialog.summary())
        dialog.Destroy()

    def on_check_updates(self, event):
        if updater.store_app_id():
            self.announce("The Microsoft Store updates this copy. Opening it.")
            os.startfile(updater.STORE_UPDATES_URL)  # nosec B606
            return
        if updater.updated_by_system():
            self.announce("Your system's software updates include blindDL.")
            return
        dialog = UpdateDialog(
            self, on_changed=lambda: self.announce("Tools updated. Restart blindDL.")
        )
        result = dialog.ShowModal()
        dialog.Destroy()
        if result == wx.ID_OK:
            self._quitting = True
            self.Close()

    def on_check_subs(self, event):
        self.announce("Checking all subscriptions...")
        threading.Thread(target=self._check_subs_worker, daemon=True).start()

    def on_add_subscription(self, event):
        self.show_tab(TAB_SUBS)
        self.subs_panel.on_add(event)

    def on_podcast_archiver(self, event=None):
        dialog = PodcastArchiverDialog(self)
        try:
            dialog.ShowModal()
        finally:
            dialog.Destroy()

    def _check_subs_worker(self):
        self.subs.check_all()
        wx.CallAfter(self._refresh_subscriptions)
        wx.CallAfter(self.announce, "Subscription check complete.")

    def on_report_issue(self, event):
        from .. import __version__
        from .about_dialog import report_issue

        report_issue(self, "serrebidev/blindDL", f"blindDL {__version__}")

    def on_about(self, event):
        from .. import __version__
        from .about_dialog import serrebi_links, show_about

        show_about(
            self,
            f"About {APP_NAME}",
            f"blindDL {__version__}",
            "Accessible media downloader.\n"
            "MIT licensed. Copyright (c) 2024-2026 "
            "serrebidev and contributors.\n\n"
            "Tabs: Ctrl+1-7, or Ctrl+8-9 for Soulseek Chat and Messages "
            "when enabled. URL: Ctrl+L. Search: Ctrl+F.\n"
            "Play from URL or Search without downloading, or use Library "
            "to play completed downloads.\n"
            "Search also finds free books, audiobooks, old-time radio, "
            "movies and TV. Downloaded books open in your usual reader "
            "from the Library tab.\n"
            "Search type narrows a music search to a track title, an album "
            "or an artist. Album lists whole releases; Enter on one "
            "downloads the tracks you keep.\n"
            "Status messages are spoken as they appear; Settings, Window "
            "turns that off.\n"
            "blindDL can download and install a new release when it starts "
            "and every 12 hours; see Settings, "
            "Window. Help, Check for updates does it now.\n"
            "Torrent results open in your own BitTorrent client, or download "
            "here when Settings, Torrents says so. Add your Prowlarr or "
            "Jackett in Tools, My torrent indexers to search private "
            "trackers too.\n\n"
            "Author: serrebidev.",
            serrebi_links("serrebidev/blindDL", "serrebi/blindDL"),
        )

    # -- closing and the system tray --------------------------------------------

    def on_exit(self, event=None):
        """File > Exit: leave for good, whatever closing is set to do."""
        self._quitting = True
        self.Close()

    def _apply_tray_setting(self):
        """Add or remove the tray icon to match the current settings.

        One icon serves both ways of getting there, so it exists while either
        closing or minimizing is set to hide the window.
        """
        wanted = bool(
            self.config["minimize_to_tray"] or self.config["tray_on_minimize"]
        )
        if wanted and self.tray is None:
            self.tray = TrayIcon(
                self,
                on_restore=self.restore_from_tray,
                on_exit=self.on_exit,
                hotkey_label=self._hotkey_label(),
            )
            if not self.tray.is_available():
                self.tray.dispose()
                self.tray = None
                self.announce(
                    "Windows could not install the blindDL tray icon, so the "
                    "window will remain visible when minimized or closed."
                )
        elif not wanted and self.tray is not None:
            # Nothing can bring the window back once the icon is gone, so it
            # only leaves while the window is on screen.
            self.restore_from_tray()
            self.tray.dispose()
            self.tray = None

    def _hotkey_label(self):
        """The configured global hotkey as the user wrote it, or "" when off."""
        return str(self.config.get("global_hotkey", "") or "").strip()

    def _apply_hotkey_setting(self):
        """Register the configured global hotkey, or drop it when switched off.

        Windows-only: RegisterHotKey does not exist anywhere else, so
        anywhere else this is a no-op and the setting is inert.
        """
        if not global_hotkey.supported():
            return
        if self._hotkey_window is None:
            self._hotkey_window = global_hotkey.new_hotkey_window(
                self.on_global_hotkey
            )
        text = self._hotkey_label()
        try:
            registered = self._hotkey_window.register(text)
        except ValueError:
            # A hand-edited or older setting must not stop blindDL starting.
            registered = False
        if not registered:
            self.announce(
                f"blindDL could not register the global hotkey {text}: "
                "another program may already be using it. Pick a different "
                "one in Settings, Interface."
            )
        if self.tray is not None:
            self.tray.hotkey_label = text

    def on_global_hotkey(self):
        """The global hotkey: hide the window in the tray, or bring it back."""
        if self._closing:
            return
        if self.IsShown() and not self.IsIconized():
            if self.tray is not None and self.config["minimize_to_tray"]:
                self._hide_to_tray()
            else:
                self.Iconize(True)
        else:
            self.restore_from_tray()

    def restore_from_tray(self):
        """Bring the window back and put the user where they left off."""
        if self._closing:
            return
        pending_hide = getattr(self, "_tray_hide_timer", None)
        if pending_hide is not None and pending_hide.IsRunning():
            pending_hide.Stop()
        if self.IsIconized():
            self.Iconize(False)
        self.Show()
        self.Raise()
        # Showing and raising are asynchronous native operations. Restore the
        # exact child after Windows has finished them; the activation handler
        # uses the same path for ordinary Alt+Tab and Windows+M round-trips.
        wx.CallAfter(self._restore_last_child_focus, True)

    def _hide_to_tray(self):
        if self.tray is None or not self.tray.is_available():
            self.Show()
            if self.IsIconized():
                self.Iconize(False)
            self.Raise()
            self.announce(
                "The system tray icon is unavailable, so blindDL was left open."
            )
            return False
        self.Hide()
        self.tray.notify_hidden()
        hotkey = self._hotkey_label()
        how = f"press {hotkey}, " if hotkey else ""
        self.announce(
            f"{APP_NAME} is still running in the system tray. Click the blue "
            f"B icon, {how}or launch blindDL again to restore it."
        )
        return True

    def on_iconize(self, event):
        """Minimizing hides the window in the tray when that is switched on."""
        event.Skip()
        if (
            self._closing
            or not event.IsIconized()
            or self.tray is None
            or not self.config["tray_on_minimize"]
        ):
            return
        # Let Windows finish its native minimize transition before changing
        # the state again. Doing both inside EVT_ICONIZE races Explorer: the
        # taskbar can restore the button after Hide() has removed it.
        wx.CallAfter(self._finish_minimize_to_tray)

    def _finish_minimize_to_tray(self):
        if (
            self._closing
            or not self.config["tray_on_minimize"]
            or not self.IsIconized()
        ):
            return
        self.Iconize(False)
        self._hide_to_tray()

    def on_close(self, event):
        if self._closing:
            return
        if (
            not self._quitting
            and self.tray is not None
            and self.config["minimize_to_tray"]
            and event.CanVeto()
        ):
            event.Veto()
            # Windows may make a vetoed close window visible again after this
            # handler returns. Hiding on the next event-loop turn avoids that
            # close-transition race.
            self._tray_hide_timer = wx.CallLater(100, self._hide_to_tray)
            return
        self._closing = True
        for timer_name in (
            "_background_start_timer",
            "_assoc_prompt_timer",
            "_tray_hide_timer",
            "_update_timer",
            "_update_idle_timer",
            "_auto_clear_timer",
        ):
            timer = getattr(self, timer_name, None)
            if timer is not None and timer.IsRunning():
                timer.Stop()
        soulseek_backend.remove_listener(self._queue_soulseek_event)
        self.sounds.shutdown()
        self.queue_panel.shutdown()
        if self.chat_panel is not None:
            self.chat_panel.shutdown()
        if self.messages_panel is not None:
            self.messages_panel.shutdown()
        if self.friends_panel is not None:
            self.friends_panel.shutdown()
        self.search_panel.shutdown()
        self.url_panel.shutdown()
        self.library_panel.shutdown()
        self.uploads_panel.shutdown()
        self.subs_panel.shutdown()
        self.downloads_panel.shutdown()
        self.subs.stop()
        for shutdown in (
            # Active rows become resumable Queued rows on the next start, and
            # completed seeds are recorded before libtorrent is shut down.
            self.queue.shutdown,
            # Seeding stops here, so this is the last chance to write down how
            # far each torrent got.
            torrent_engine.shutdown,
            # This writes Soulseek share and transfer caches and closes
            # listening ports before the native window disappears.
            soulseek_backend.shutdown,
        ):
            try:
                shutdown()
            except Exception:  # noqa: BLE001 - the window must still close
                logging.getLogger(__name__).exception("Shutdown step failed")
        if self.tray is not None:
            self.tray.dispose()
            self.tray = None
        if self._hotkey_window is not None:
            self._hotkey_window.destroy()
            self._hotkey_window = None
        self.Destroy()

    # -- automatic dependency updates -------------------------------------------

    def _external_dependencies_worker(self):
        """Find out what is missing without blocking the accessible UI.

        Looking for VLC and the rest touches the disk and the PATH, so it
        happens off the main thread. The installation itself belongs to a
        window: it takes minutes, and doing it silently left nothing to read.
        """
        try:
            missing = updater.missing_external_tools()
            if not missing:
                return
            wx.CallAfter(self._show_external_tools_dialog, missing)
        except Exception:  # noqa: BLE001 - background best effort
            return

    def _housekeeping_worker(self):
        """Clear up what a music search leaves behind it.

        Two things outlive the search that made them. musicdl keeps a
        scratch folder per site per search, with half-finished downloads in
        it, and never removes them: hundreds of megabytes after a few
        weeks. And on Windows its Deezer and Qobuz parsers used to register
        a spotiflac:// handler before opening a browser to approve
        themselves; if blindDL closed while one was open, the handler
        stayed, and Windows went on offering it. Nothing registers it now,
        so any that is left is swept up here.
        """
        try:
            # Imported here rather than at the top: pulling musicdl in costs
            # seconds, and nothing else at startup needs it.
            from .. import musicdl_backend

            musicdl_backend.remove_stale_url_handler()
            # An hour old and nothing has been written to it since, so it
            # cannot belong to a download this session is still running.
            musicdl_backend.clear_cache(older_than_s=3600)
        except Exception:  # noqa: BLE001 - housekeeping is a best effort
            return

    def _show_external_tools_dialog(self, packages):
        """Open the install-progress window, unless one is already open."""
        if self._closing or self._tools_dialog is not None:
            return
        self._tools_dialog = ExternalToolsDialog(
            self, packages, on_finished=self._external_tools_finished
        )
        self._tools_dialog.Show()

    def _external_tools_finished(self, ok):
        # The dialog speaks the outcome itself, so this only writes it where
        # NVDA+End can find it again and lets a later run open a new window.
        self._tools_dialog = None
        if self._closing:
            return
        self.announce(tools_dialog_result(ok), speak=False)

    def _schedule_auto_clear(self):
        """Clear the finished rows once the burst of them has stopped."""
        timer = getattr(self, "_auto_clear_timer", None)
        if timer is not None and timer.IsRunning():
            timer.Restart(AUTO_CLEAR_DELAY_MS)
            return
        self._auto_clear_timer = wx.CallLater(
            AUTO_CLEAR_DELAY_MS, self._auto_clear_finished
        )

    def _auto_clear_finished(self):
        if self._closing:
            return
        self.queue.remove_completed()
        self.downloads_panel.refresh_all()

    def _start_update_checks(self):
        """Check for an update now, then keep checking on the saved interval."""
        self._update_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_update_tick, self._update_timer)
        self._update_timer.Start(UPDATE_TICK_MS)
        # Startup is the one check that does not wait for the interval. A
        # release that landed while blindDL was closed should be found when
        # it opens, not up to twelve hours afterwards.
        self._maybe_auto_update(force=True)

    def _on_update_tick(self, event):
        self._maybe_auto_update()

    def _maybe_auto_update(self, force=False):
        if (self._closing or not self.config["auto_update"]
                or updater.store_app_id() or updater.updated_by_system()):
            return
        # A check that is still running has not finished paying for itself;
        # starting a second one would only duplicate the network calls.
        if self._update_checking or self._pending_update is not None:
            return
        if not force:
            interval = max(1, int(self.config["update_check_hours"])) * 3600
            if time.time() - float(self.config["last_update_check"]) < interval:
                return
        self.config["last_update_check"] = time.time()
        self.config.save()
        self._update_checking = True
        threading.Thread(
            target=self._auto_update_worker, daemon=True, name="blinddl-updater"
        ).start()

    def _auto_update_worker(self):
        lines = []

        def log(line):
            lines.append(line)

        try:
            if getattr(sys, "frozen", False):
                self._check_for_release(log)
                return
            updater.ensure_deno(log)
            changed = updater.run_full_update(log)
            if changed:
                wx.CallAfter(self.announce, "Tools updated. Restart blindDL.")
        except Exception:  # noqa: BLE001 - background best effort
            return
        finally:
            self._update_checking = False

    def _check_for_release(self, log):
        """Look for a newer blindDL, and fetch it when asked to.

        A check that cannot reach Forgejo says nothing: this runs on its own
        every twelve hours, and a passing network fault is not news. A
        download that fails after an update *was* found is worth saying,
        because by then something was expected to happen. So is an install
        that was staged last time and never took.
        """
        # An update that had to rename a file aside to get past it leaves
        # the husk behind if it was still held as the helper finished. It
        # will not be held now, an application start later.
        try:
            updater.sweep_replaced_files()
        except Exception:  # noqa: BLE001 - tidying must not stop the check
            pass
        # The helper that finishes an update runs after blindDL has closed,
        # so a failure there has no window to appear in. It writes down what
        # happened instead, and this is where that gets read out.
        try:
            failure = updater.last_update_failure(forget=False)
        except Exception:  # noqa: BLE001 - never block the check itself
            failure = None
        if failure:
            wx.CallAfter(self.announce, failure)
            # Keep the application usable after a post-exit helper failure.
            # A blind automatic retry would close and restart into the same
            # failure indefinitely. Help, Check for updates consumes the
            # failure record and is the explicit retry path.
            return
        try:
            update = updater.check_for_app_update(log)
        except Exception:  # noqa: BLE001 - a network blip must not nag
            return
        if update is None:
            return
        wx.CallAfter(
            self.announce, f"Downloading blindDL {update.version}..."
        )
        try:
            package = updater.download_app_update(
                update, log, progress=self._announce_update_progress
            )
        except Exception as exc:  # noqa: BLE001 - the user was expecting this
            wx.CallAfter(
                self.announce, f"Automatic update failed: {exc}"
            )
            return
        wx.CallAfter(self._update_downloaded, update, package)

    def _announce_update_progress(self, line):
        """Say one download-progress line from the updater's own thread.

        An update that says "Downloading blindDL 1.2.3..." and then goes
        quiet for two minutes cannot be told from one that has stalled,
        so the percentages are spoken as they arrive.
        """
        wx.CallAfter(self.announce, line)

    def _update_downloaded(self, update, package):
        if self._closing:
            return
        self._pending_update = (update, package)
        self._pending_update_announced = False
        self._install_pending_update()

    def _install_pending_update(self):
        """Install the downloaded update once nothing is mid-download.

        Finishing an update restarts blindDL. The queue does turn active
        rows back into resumable ones on the way out, so nothing is lost
        either way, but pulling the window away from someone in the middle
        of a download is not something to do unasked.
        """
        if self._closing or self._pending_update is None:
            return
        update, package = self._pending_update
        active, queued, _done, _failed = self.queue.counts()
        if active or queued or self._in_use():
            if not self._pending_update_announced:
                self._pending_update_announced = True
                self.announce(
                    f"blindDL {update.version} is ready and installs once "
                    "downloads and playback finish."
                )
            self._start_update_idle_timer()
            return
        self._stop_update_idle_timer()
        self._pending_update = None
        self.announce(f"Installing blindDL {update.version}...")
        threading.Thread(
            target=self._install_update_worker,
            args=(update, package),
            daemon=True,
            name="blinddl-auto-install",
        ).start()

    def _in_use(self):
        """Whether something is playing, or a dialog is waiting for an answer."""
        return any(player.is_playing() for player in self._players()) or any(
            isinstance(window, wx.Dialog) and window.IsModal()
            for window in wx.GetTopLevelWindows())

    def _install_update_worker(self, update, package):
        lines = []
        try:
            exit_to_update = updater.install_app_update(
                update, package, lines.append
            )
        except Exception as exc:  # noqa: BLE001 - shown on the status bar
            wx.CallAfter(self.announce, f"Automatic update failed: {exc}")
            return
        wx.CallAfter(self._update_started, update, exit_to_update)

    def _update_started(self, update, exit_to_update):
        if self._closing:
            return
        if exit_to_update:
            # Closing this way runs the ordinary shutdown, so the queue,
            # torrents and Soulseek shares are all written down first.
            self.announce(
                f"Installing blindDL {update.version}; it will restart."
            )
            self._quitting = True
            self.Close()
            return
        self.announce(
            f"blindDL {update.version} was downloaded. Finish the install "
            "to use it."
        )

    def _start_update_idle_timer(self):
        if self._update_idle_timer is None:
            self._update_idle_timer = wx.Timer(self)
            self.Bind(
                wx.EVT_TIMER, self._on_update_idle_tick, self._update_idle_timer
            )
        if not self._update_idle_timer.IsRunning():
            self._update_idle_timer.Start(UPDATE_IDLE_TICK_MS)

    def _stop_update_idle_timer(self):
        if self._update_idle_timer is not None:
            self._update_idle_timer.Stop()

    def _on_update_idle_tick(self, event):
        self._install_pending_update()

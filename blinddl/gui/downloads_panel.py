# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Downloads tab: queued and running downloads, and a finished section.

The two are separate lists rather than one list sorted by status. A queue
that mixes them makes the one question the tab is opened to answer -- what
is still going -- into a search through everything that ever finished, and
arrow keys are the only way through a list. Here the running downloads are
the whole of the first list, and the finished ones are out of the way in
the second until they are wanted.
"""

import os
import threading

import wx

from .. import describe, torrent_engine
from ..downloader import (
    ACTIVE_STATUSES,
    FINISHED_STATUSES,
    PAUSABLE_KINDS,
    STATUS_DOWNLOADING,
    STATUS_PAUSED,
    STATUS_QUEUED,
)
from ..runtime import open_file, open_folder, open_or_announce
from .description_dialog import (
    ACTION_DOWNLOAD,
    ACTION_MAKE,
    ACTION_PLAY,
    DescriptionDialog,
)
from .listctrl import ListCtrl

COLUMNS = ("Title", "Status", "Progress", "Speed", "ETA", "Error")


class DownloadsPanel(wx.Panel):
    def __init__(self, parent, frame):
        super().__init__(parent)
        self.frame = frame
        self.closing = False
        self._rows = {}  # item.id -> (list control, row index)
        self._values = {}  # item.id -> last values written to that row

        sizer = wx.BoxSizer(wx.VERTICAL)

        active_label = wx.StaticText(self, label="&Downloads:")
        self.list = self._make_list(
            "Downloads",
            "Queued and running downloads. Select one or more items; Context "
            "Menu opens actions. Delete removes the selection; Shift Delete "
            "deletes its data.")
        finished_label = wx.StaticText(self, label="&Finished downloads:")
        self.finished_list = self._make_list(
            "Finished downloads",
            "Downloads that finished, failed or were cancelled. Select one "
            "or more items; Context Menu opens actions. Delete removes the "
            "selection; Shift Delete deletes its data.")

        sizer.Add(active_label, 0, wx.LEFT | wx.TOP, 8)
        sizer.Add(self.list, 1, wx.EXPAND | wx.ALL, 8)
        sizer.Add(finished_label, 0, wx.LEFT, 8)
        sizer.Add(self.finished_list, 1, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(sizer)

    def _make_list(self, name, help_text):
        control = ListCtrl(self, style=wx.LC_REPORT)
        control.SetName(name)
        control.SetHelpText(help_text)
        for index, heading in enumerate(COLUMNS):
            control.InsertColumn(index, heading)
        control.SetColumnWidth(0, 300)
        control.Bind(wx.EVT_CONTEXT_MENU, self.on_downloads_menu)
        control.Bind(wx.EVT_KEY_DOWN, self.on_list_key)
        return control

    # -- updates from the queue (main thread) ------------------------------

    def update_item(self, item):
        target = (self.finished_list if item.status in FINISHED_STATUSES
                  else self.list)
        known = self._rows.get(item.id)
        if known is not None and known[0] is not target:
            # The download just crossed into the finished section. Taking a
            # row out of the middle of a list renumbers everything under it,
            # so both lists are rebuilt -- a download crosses this line once.
            self.refresh_all()
            return
        if known is None:
            row = target.GetItemCount()
            target.InsertItem(row, item.title)
            self._rows[item.id] = (target, row)
        else:
            row = known[1]
        if (item.status == STATUS_DOWNLOADING and
                item.kind in ("musicdl", "adult", "soulseek") and
                not item.percent):
            progress = "in progress"
        elif item.percent:
            progress = f"{item.percent:.0f}%"
        else:
            progress = ""
        values = (
            item.title,
            item.status,
            progress,
            item.speed,
            item.eta,
            item.error,
        )
        previous = self._values.get(item.id)
        # InsertItem already wrote a new row's title.
        start = 1 if previous is None else 0
        for column in range(start, len(values)):
            if previous is None or previous[column] != values[column]:
                target.SetItem(row, column, values[column])
        self._values[item.id] = values

    def shutdown(self):
        self.closing = True

    def refresh_all(self):
        selected = {item_id for item_id, (control, row) in self._rows.items()
                    if control.IsSelected(row)}
        focused = {item_id for item_id, (control, row) in self._rows.items()
                   if control.GetFocusedItem() == row}
        self.list.DeleteAllItems()
        self.finished_list.DeleteAllItems()
        self._rows.clear()
        self._values.clear()
        for item in self.frame.queue.items:
            self.update_item(item)
        for item_id, (control, row) in self._rows.items():
            if item_id in selected:
                control.Select(row)
            if item_id in focused:
                control.Focus(row)

    # -- actions -------------------------------------------------------------

    def _event_list(self, event):
        """The list a context menu was asked for, defaulting to the top one."""
        control = event.GetEventObject()
        if control is self.finished_list:
            return self.finished_list
        return self.list

    def _selected_rows(self, control):
        rows = []
        row = control.GetFirstSelected()
        while row != -1:
            rows.append(row)
            row = control.GetNextSelected(row)
        return rows

    def _selected_items(self, control):
        selected_rows = set(self._selected_rows(control))
        item_ids = [item_id for item_id, (owner, row) in self._rows.items()
                    if owner is control and row in selected_rows]
        return [item for item_id in item_ids
                if (item := self.frame.queue._find(item_id)) is not None]

    def _target_context_item(self, event, control):
        """Make a right-clicked row the target while preserving a group click."""
        position = event.GetPosition()
        if position == wx.DefaultPosition:
            if not self._selected_rows(control):
                focused = control.GetFocusedItem()
                if focused >= 0:
                    control.Select(focused)
            return
        row, _flags = control.HitTest(control.ScreenToClient(position))
        if row < 0 or control.IsSelected(row):
            return
        for selected in self._selected_rows(control):
            control.Select(selected, False)
        control.Focus(row)
        control.Select(row)

    def on_downloads_menu(self, event):
        control = self._event_list(event)
        self._target_context_item(event, control)
        selected = self._selected_items(control)
        menu = wx.Menu()
        start = menu.Append(wx.ID_ANY, "&Start or resume selected")
        pause = menu.Append(wx.ID_ANY, "&Pause selected")
        cancel = menu.Append(wx.ID_ANY, "&Cancel selected")
        restart = menu.Append(wx.ID_ANY, "&Restart selected")
        stop_seeding = menu.Append(wx.ID_ANY, "Stop &seeding")
        menu.AppendSeparator()
        open_result = menu.Append(wx.ID_ANY, "&Open downloaded item")
        show_result = menu.Append(wx.ID_ANY, "Show in &folder")
        described = menu.Append(wx.ID_ANY, "Find &audio description...")
        menu.AppendSeparator()
        remove = menu.Append(wx.ID_ANY, "&Remove from list")
        delete_data = menu.Append(wx.ID_ANY, "&Delete with data...")
        clear_finished = menu.Append(wx.ID_ANY, "Clear &finished")
        menu.AppendSeparator()
        select_all = menu.Append(wx.ID_ANY, "Select &all")
        clear_selection = menu.Append(wx.ID_ANY, "Clear &selection")
        start.Enable(any(item.status == STATUS_PAUSED for item in selected))
        pause.Enable(any(
            item.status == STATUS_QUEUED or (
                item.status == STATUS_DOWNLOADING and item.kind in PAUSABLE_KINDS
            ) for item in selected
        ))
        cancel.Enable(any(item.status in ACTIVE_STATUSES for item in selected))
        restart.Enable(any(
            item.status in FINISHED_STATUSES and not item.seeding
            for item in selected
        ))
        stop_seeding.Enable(bool(self._seeding_keys(selected)))
        paths = [self._result_path(item) for item in selected]
        open_result.Enable(len(selected) == 1 and bool(paths[0])
                           if selected else False)
        show_result.Enable(len(selected) == 1 and bool(paths[0])
                           if selected else False)
        described.Enable(len(selected) == 1
                         and self._can_describe(selected[0]))
        removable = [item for item in selected
                     if item.status != STATUS_DOWNLOADING and not item.seeding]
        remove.Enable(bool(removable))
        delete_data.Enable(bool(removable) and all(
            self.frame.queue.can_delete_data(item) for item in removable
        ))
        clear_finished.Enable(any(
            item.status in FINISHED_STATUSES and not item.seeding
            for item in self.frame.queue.items))
        clear_selection.Enable(bool(selected))
        select_all.Enable(
            control.GetSelectedItemCount() < control.GetItemCount())
        menu.Bind(wx.EVT_MENU, lambda e: self.on_resume(e, control), start)
        menu.Bind(wx.EVT_MENU, lambda e: self.on_pause(e, control), pause)
        menu.Bind(wx.EVT_MENU, lambda e: self.on_cancel(e, control), cancel)
        menu.Bind(wx.EVT_MENU, lambda e: self.on_restart(e, control), restart)
        menu.Bind(wx.EVT_MENU, lambda e: self.on_stop_seeding(e, control),
                  stop_seeding)
        menu.Bind(wx.EVT_MENU, lambda e: self.on_open(e, control), open_result)
        menu.Bind(wx.EVT_MENU, lambda e: self.on_show_folder(e, control),
                  show_result)
        menu.Bind(wx.EVT_MENU, lambda e: self.on_audio_description(e, control),
                  described)
        menu.Bind(wx.EVT_MENU, lambda e: self.on_remove(e, control), remove)
        menu.Bind(wx.EVT_MENU, lambda e: self.on_delete_data(e, control),
                  delete_data)
        menu.Bind(wx.EVT_MENU, self.on_clear, clear_finished)
        menu.Bind(wx.EVT_MENU, lambda e: self._select_all(e, control),
                  select_all)
        menu.Bind(wx.EVT_MENU, lambda e: self._clear_selection(e, control),
                  clear_selection)
        control.PopupMenu(menu)
        menu.Destroy()

    @staticmethod
    def _result_path(item):
        path = str(getattr(item, "result_path", "") or "")
        return path if path and os.path.exists(path) else ""

    # -- audio description -----------------------------------------------------

    @staticmethod
    def _can_describe(item):
        """Whether this row is one audio description can be found for."""
        return (getattr(item, "kind", "") == "ytdlp"
                and isinstance(getattr(item, "payload", None), str)
                and item.payload.startswith("http"))

    def on_audio_description(self, event=None, control=None):
        """Look for the description of one download, and offer what is there.

        Three things can describe a video and they are tried in order of
        how much they can be trusted: the track the video carries, a
        described version somebody published, and -- only when neither
        exists -- one made here from the picture.
        """
        control = control if control is not None else self.list
        selected = self._selected_items(control)
        if len(selected) != 1 or not self._can_describe(selected[0]):
            self.frame.announce(
                "Choose one download from a video site to look for its "
                "audio description.")
            return
        item = selected[0]
        self.frame.announce(f"Looking for audio description for {item.title}...")
        threading.Thread(
            target=self._find_description, args=(item,), daemon=True,
            name="blinddl-description-search",
        ).start()

    def _find_description(self, item):
        config = self.frame.config
        try:
            track = describe.described_track(item.payload, config)
        except Exception:  # noqa: BLE001 - the search below may still answer
            track = None
        if track is not None:
            # A description written by the publisher beats anything found or
            # made afterwards, so it is worth saying even though there is
            # nothing to choose.
            note = str(track.get("format_note") or track.get("format") or "")
            wx.CallAfter(
                self.frame.announce,
                "This video carries its own audio description"
                + (f" ({note})" if note else "")
                + ". Playing it described means choosing that track when "
                "downloading, with Choose an exact stream on the URL tab.",
            )
        try:
            candidates = describe.described_versions(item.title)
        except Exception as exc:  # noqa: BLE001 - said, not raised
            wx.CallAfter(
                self.frame.announce,
                f"Could not search for a described version: {exc}")
            return
        wx.CallAfter(self._offer_description, item, candidates)

    def _offer_description(self, item, candidates):
        if self.closing:
            return
        dialog = DescriptionDialog(
            self, item.title, candidates,
            can_make=bool(self._result_path(item)))
        try:
            if dialog.ShowModal() != wx.ID_OK:
                return
            action, candidate = dialog.action, dialog.selected()
        finally:
            dialog.Destroy()
        if action == ACTION_DOWNLOAD and candidate:
            added = self.frame.queue.add_ytdlp(
                candidate["url"], f"{candidate['title']} (audio described)")
            self.frame.announce(f"Queued the described version: {added.title}")
            self.frame.show_downloads_tab()
        elif action == ACTION_PLAY and candidate:
            # Played through the URL tab rather than here: that tab is the
            # one with a player in it, and this is the same thing as pasting
            # the link there and pressing Play.
            self.frame.url_panel.url_text.SetValue(candidate["url"])
            self.frame.show_tab(0)
            self.frame.url_panel.on_play_url(None)
        elif action == ACTION_MAKE:
            self._make_description(item)

    def _make_description(self, item):
        path = self._result_path(item)
        if not path:
            self.frame.announce(
                "Download it first: a description is made from the video "
                "itself.")
            return
        self.frame.announce(
            "Making an audio description. This takes a few minutes.")
        threading.Thread(
            target=self._make_description_worker, args=(item, path),
            daemon=True, name="blinddl-description-make",
        ).start()

    def _make_description_worker(self, item, path):
        def say(line):
            wx.CallAfter(self.frame.announce, line)

        try:
            written = describe.make_description(path, log=say)
        except Exception as exc:  # noqa: BLE001 - said, not raised
            wx.CallAfter(
                self.frame.announce,
                f"Could not make an audio description: {exc}")
            return
        wx.CallAfter(
            self.frame.announce,
            f"Audio description saved beside the download as "
            f"{os.path.basename(written)}. Play the file and it is read out "
            "as the video reaches each moment.")

    def on_resume(self, event, control=None):
        control = control if control is not None else self.list
        items = [item for item in self._selected_items(control)
                 if item.status == STATUS_PAUSED]
        with self.frame.queue.single_save():
            count = sum(bool(self.frame.queue.resume(item.id)) for item in items)
        self.frame.announce(f"Resumed {count} download{'s' if count != 1 else ''}.")

    def on_pause(self, event, control=None):
        control = control if control is not None else self.list
        items = self._selected_items(control)
        with self.frame.queue.single_save():
            count = sum(bool(self.frame.queue.pause(item.id)) for item in items)
        self.frame.announce(f"Pausing {count} download{'s' if count != 1 else ''}.")

    def on_restart(self, event, control=None):
        control = control if control is not None else self.finished_list
        items = self._selected_items(control)
        with self.frame.queue.single_save():
            count = sum(bool(self.frame.queue.retry(item.id)) for item in items)
        self.frame.announce(f"Restarted {count} download{'s' if count != 1 else ''}.")

    def on_open(self, event, control=None):
        items = self._selected_items(control or self.finished_list)
        if len(items) == 1 and (path := self._result_path(items[0])):
            open_or_announce(open_file, path, self.frame.announce)

    def on_show_folder(self, event, control=None):
        items = self._selected_items(control or self.finished_list)
        if len(items) == 1 and (path := self._result_path(items[0])):
            folder = path if os.path.isdir(path) else os.path.dirname(path)
            open_or_announce(open_folder, folder, self.frame.announce)

    def _removable(self, items):
        """The selected rows that are neither running nor still seeding."""
        return [item for item in items
                if item.status != STATUS_DOWNLOADING and not item.seeding]

    def on_remove(self, event, control=None):
        control = control if control is not None else self.finished_list
        items = self._selected_items(control)
        if not items:
            self.frame.announce("Select a download to remove.")
            return
        removable = self._removable(items)
        if not removable:
            self.frame.announce(
                "The selected downloads are still downloading or seeding; "
                "cancel or stop them first.")
            return
        with self.frame.queue.single_save():
            count = sum(bool(self.frame.queue.remove(item.id))
                        for item in removable)
        self.refresh_all()
        self.frame.announce(f"Removed {count} download{'s' if count != 1 else ''}.")

    def on_delete_data(self, event, control=None):
        control = control if control is not None else self.finished_list
        selected = self._selected_items(control)
        if not selected:
            self.frame.announce("Select a download first.")
            return
        removable = self._removable(selected)
        if not removable:
            self.frame.announce(
                "The selected downloads are still downloading or seeding; "
                "cancel or stop them first.")
            return
        items = [item for item in removable
                 if self.frame.queue.can_delete_data(item)]
        if not items:
            self.frame.announce("No selected downloads have known data to delete.")
            return
        answer = wx.MessageBox(
            f"Permanently delete the downloaded data for {len(items)} selected "
            f"download{'s' if len(items) != 1 else ''}?",
            "Delete download data", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
            self,
        )
        if answer != wx.YES:
            return
        with self.frame.queue.single_save():
            count = sum(bool(self.frame.queue.remove(item.id, delete_data=True))
                        for item in items)
        self.refresh_all()
        self.frame.announce(
            f"Deleted data for {count} download{'s' if count != 1 else ''}.")

    def on_list_key(self, event):
        """Delete removes the selection; Shift Delete deletes its data."""
        if event.GetKeyCode() not in (wx.WXK_DELETE, wx.WXK_NUMPAD_DELETE):
            event.Skip()
            return
        control = event.GetEventObject()
        if control is not self.list and control is not self.finished_list:
            control = self.list
        if event.ShiftDown():
            self.on_delete_data(None, control)
        else:
            self.on_remove(None, control)

    def _select_all(self, event, control=None):
        control = control if control is not None else self.list
        for row in range(control.GetItemCount()):
            control.Select(row)
        count = control.GetSelectedItemCount()
        noun = "download" if count == 1 else "downloads"
        self.frame.announce(f"Selected {count} {noun}.")

    def _clear_selection(self, event, control=None):
        control = control if control is not None else self.list
        for row in self._selected_rows(control):
            control.Select(row, False)
        self.frame.announce("Selection cleared.")

    def on_cancel(self, event, control=None):
        control = control if control is not None else self.list
        items = [item for item in self._selected_items(control)
                 if item.status in ACTIVE_STATUSES]
        if not items:
            self.frame.announce("No selected downloads can be cancelled.")
            return
        with self.frame.queue.single_save():
            for item in items:
                self.frame.queue.cancel(item.id)
        if len(items) == 1:
            self.frame.announce(f"Cancelled: {items[0].title}")
        else:
            self.frame.announce(f"Cancelled {len(items)} downloads.")

    def _seeding_keys(self, items):
        """Info hashes of the selected torrents that are still seeding.

        A torrent's row says Done the moment its files are complete, but the
        engine keeps sharing it until the ratio or time limit in Settings is
        reached. This is how that is called off early.
        """
        active = {key: title for key, title, _ratio, _rate
                  in torrent_engine.seeding()}
        # A row that came as a .torrent file carries no hash of its own.
        by_title = {title.casefold(): key for key, title in active.items()}
        keys = []
        for item in items:
            if item.kind != "torrent" or not isinstance(item.payload, dict):
                continue
            key = (str(item.payload.get("infohash") or "").lower()
                   or by_title.get(item.title.casefold(), ""))
            if key in active:
                keys.append((key, item.title))
        return keys

    def on_stop_seeding(self, event, control=None):
        control = control if control is not None else self.list
        stopping = self._seeding_keys(self._selected_items(control))
        if not stopping:
            self.frame.announce("None of the selected downloads are seeding.")
            return
        stopped = []
        for key, title in stopping:
            if torrent_engine.stop_seeding(key):
                self.frame.queue.mark_torrent_stopped(key, title)
                stopped.append(title)
        if len(stopped) == 1:
            self.frame.announce(f"Stopped seeding: {stopped[0]}")
        else:
            self.frame.announce(f"Stopped seeding {len(stopped)} torrents.")

    def on_clear(self, event):
        count = sum(item.status in FINISHED_STATUSES and not item.seeding
                    for item in self.frame.queue.items)
        self.frame.queue.remove_finished()
        self.refresh_all()
        self.frame.announce(f"Cleared {count} finished downloads.")

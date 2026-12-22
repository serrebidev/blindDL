# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""The report list every panel uses.

On Windows and macOS this is wx.ListCtrl. On Linux wxWidgets draws that
control itself and tells assistive technology nothing about it: Linda and
Orca are given two unnamed empty panels and no event when a row is arrowed
to. So there the same methods are answered by wx.dataview.DataViewCtrl, which
is GTK's own tree view and reports its rows and its focus.
"""

import bisect
import ctypes

import wx
import wx.dataview as dv

NATIVE = "__WXGTK__" not in wx.PlatformInfo


class _Rows(dv.DataViewIndexListModel):
    def __init__(self, owner):
        super().__init__(0)
        self.owner = owner

    def GetColumnCount(self):
        return len(self.owner.headings)

    def GetColumnType(self, column):
        return "bool" if column == CHECK_COLUMN else "string"

    def GetValueByRow(self, row, column):
        if column == CHECK_COLUMN:
            return self.owner.IsItemChecked(row)
        return self.owner.GetItemText(row, column)

    def SetValueByRow(self, value, row, column):
        self.owner.CheckItem(row, value)
        return True


CHECK_COLUMN = 1000


class _GtkListCtrl(dv.DataViewCtrl):
    """The part of wx.ListCtrl blindDL uses, over GTK's tree view."""

    def __init__(self, parent, id=wx.ID_ANY, pos=wx.DefaultPosition,
                 size=wx.DefaultSize, style=wx.LC_REPORT):
        self.headings = []
        self._virtual = bool(style & wx.LC_VIRTUAL)
        self._texts = []
        self._checked = None
        self._selected = []  # row numbers, in order
        super().__init__(parent, id, pos, size, style=(
            dv.DV_SINGLE if style & wx.LC_SINGLE_SEL else dv.DV_MULTIPLE))
        self._rows = _Rows(self)
        self.AssociateModel(self._rows)
        # DataViewCtrl is a GtkScrolledWindow around the GtkTreeView.
        self._gtk = ctypes.CDLL("libgtk-3.so.0")
        self._gtk.gtk_bin_get_child.argtypes = [ctypes.c_void_p]
        self._gtk.gtk_bin_get_child.restype = ctypes.c_void_p
        self._tree = self._gtk.gtk_bin_get_child(int(self.GetGtkWidget()))
        self.Bind(dv.EVT_DATAVIEW_SELECTION_CHANGED, self._on_selection)
        self.Bind(dv.EVT_DATAVIEW_ITEM_ACTIVATED, self._on_activated)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_SET_FOCUS, self._on_set_focus)

    def SetName(self, name):
        """wx keeps the name to itself on GTK, so hand it to ATK as well."""
        super().SetName(name)
        atk = ctypes.CDLL("libatk-1.0.so.0")
        atk.atk_object_set_name.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        atk.atk_object_set_name.restype = None
        atk.atk_object_set_name(self._accessible(), name.encode())

    def _accessible(self):
        self._gtk.gtk_widget_get_accessible.argtypes = [ctypes.c_void_p]
        self._gtk.gtk_widget_get_accessible.restype = ctypes.c_void_p
        return self._gtk.gtk_widget_get_accessible(self._tree)

    def _announce(self, text):
        gobject = ctypes.CDLL("libgobject-2.0.so.0")
        gobject.g_signal_emit_by_name.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p]
        gobject.g_signal_emit_by_name(
            self._accessible(), b"announcement", ctypes.c_char_p(text))

    # -- events --------------------------------------------------------------

    def _send(self, binder, row):
        event = wx.ListEvent(binder.typeId, self.GetId())
        event.SetEventObject(self)
        event.SetIndex(row)
        return self.GetEventHandler().ProcessEvent(event)

    def _on_selection(self, _event=None):
        before = set(self._selected)
        self._selected = sorted(
            self._rows.GetRow(item) for item in self.GetSelections())
        now = set(self._selected)
        for binder, rows in (
            (wx.EVT_LIST_ITEM_DESELECTED, before - now),
            (wx.EVT_LIST_ITEM_SELECTED, now - before),
        ):
            # One event however many rows moved, as Windows does for Ctrl+A.
            if rows:
                focused = self.GetFocusedItem()
                self._send(binder, focused if focused in rows else min(rows))

    def _on_activated(self, event):
        self._send(wx.EVT_LIST_ITEM_ACTIVATED, self._rows.GetRow(event.GetItem()))

    def _on_set_focus(self, event):
        """Select the row focus lands on, or GTK spends the first arrow on it."""
        event.Skip()
        self._skip_headers()
        if not self._selected and self.GetItemCount():
            row = max(self.GetFocusedItem(), 0)
            self.Focus(row)
            self.Select(row)

    def _on_char_hook(self, event):
        """Keep GTK's Enter and Space away from the selection.

        GTK selects the focused row alone before activating it, so Enter on
        five selected results would download one. It also activates on Space.
        """
        row = self.GetFocusedItem()
        key = event.GetKeyCode()
        if row < 0 or event.HasAnyModifiers() or key not in (
                wx.WXK_SPACE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            event.Skip()
        elif key != wx.WXK_SPACE:
            if not self._send(wx.EVT_LIST_ITEM_ACTIVATED, row):
                self._press_default_button()
        elif self._checked is not None:
            self.CheckItem(row, not self.IsItemChecked(row))
            if not self.IsItemChecked(row):
                # GTK never calls the cell checkable, so a screen reader hears
                # it become checked and nothing when it stops being so.
                self._announce(b"not checked")
        else:
            self.Select(row)

    def _press_default_button(self):
        button = wx.GetTopLevelParent(self).GetDefaultItem()
        if button is not None and button.IsEnabled():
            event = wx.CommandEvent(wx.EVT_BUTTON.typeId, button.GetId())
            event.SetEventObject(button)
            button.GetEventHandler().ProcessEvent(event)

    # -- columns -------------------------------------------------------------

    def GetColumnCount(self):
        return len(self.headings)

    def InsertColumn(self, index, heading, format=wx.LIST_FORMAT_LEFT,
                     width=wx.COL_WIDTH_DEFAULT):
        self.headings.insert(index, heading)
        self.AppendTextColumn(heading, index, width=width)
        return index

    def _skip_headers(self):
        """Keep Shift+Tab out of the column headers, which do nothing here.

        wx makes them focusable as the window is shown, so a call made while
        the list is being built would be undone.
        """
        gtk = self._gtk
        gtk.gtk_tree_view_get_column.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gtk.gtk_tree_view_get_column.restype = ctypes.c_void_p
        gtk.gtk_tree_view_column_get_button.argtypes = [ctypes.c_void_p]
        gtk.gtk_tree_view_column_get_button.restype = ctypes.c_void_p
        gtk.gtk_widget_set_can_focus.argtypes = [ctypes.c_void_p, ctypes.c_int]
        for index in range(super().GetColumnCount()):
            gtk.gtk_widget_set_can_focus(gtk.gtk_tree_view_column_get_button(
                gtk.gtk_tree_view_get_column(self._tree, index)), 0)

    def _column(self, index):
        return super().GetColumn(index + (self._checked is not None))

    def GetColumn(self, index):
        column = wx.ListItem()
        column.SetText(self.headings[index])
        return column

    def SetColumn(self, index, column):
        self.headings[index] = column.GetText()
        self._column(index).SetTitle(column.GetText())
        return True

    def SetColumnWidth(self, index, width):
        if width in (wx.LIST_AUTOSIZE, wx.LIST_AUTOSIZE_USEHEADER):
            width = wx.COL_WIDTH_AUTOSIZE
        self._column(index).SetWidth(width)
        return True

    # -- rows ----------------------------------------------------------------

    def IsVirtual(self):
        return self._virtual

    def GetItemCount(self):
        return self._rows.GetCount()

    def SetItemCount(self, count):
        have = self.GetItemCount()
        for _row in range(have, count):
            self._rows.RowAppended()
        if count == 0:
            self._rows.Reset(0)
        elif count < have:
            self._rows.RowsDeleted(list(range(count, have)))
        self._selected = [row for row in self._selected if row < count]

    def Refresh(self, *args, **kwargs):
        super().Refresh(*args, **kwargs)
        if self._virtual:
            for row in range(self.GetItemCount()):
                self._rows.RowChanged(row)

    def InsertItem(self, row, text):
        row = min(row, len(self._texts))
        self._texts.insert(row, {0: str(text)})
        if self._checked is not None:
            self._checked.insert(row, False)
        self._selected = [at + (at >= row) for at in self._selected]
        self._rows.RowInserted(row)
        return row

    def SetItem(self, row, column, text):
        self._texts[row][column] = str(text)
        # RowValueChanged would repaint without telling screen readers.
        self._rows.RowChanged(row)
        return True

    def GetItemText(self, row, column=0):
        if self._virtual:
            return self.OnGetItemText(row, column)
        return self._texts[row].get(column, "")

    def DeleteAllItems(self):
        self._texts.clear()
        if self._checked is not None:
            self._checked.clear()
        self._selected = []
        self._rows.Reset(0)
        return True

    # -- focus and selection -------------------------------------------------

    def _has(self, row):
        return 0 <= row < self.GetItemCount()

    def GetFocusedItem(self):
        item = self.GetCurrentItem()
        return self._rows.GetRow(item) if item.IsOk() else -1

    def Focus(self, row):
        if self._has(row):
            self.SetCurrentItem(self._rows.GetItem(row))
            self.EnsureVisible(row)

    def EnsureVisible(self, row):
        if self._has(row):
            super().EnsureVisible(self._rows.GetItem(row))

    def Select(self, row, on=1):
        if not self._has(row) or bool(on) == self.IsSelected(row):
            return
        item = self._rows.GetItem(row)
        if not on:
            self.Unselect(item)
            self._selected.remove(row)
            self._send(wx.EVT_LIST_ITEM_DESELECTED, row)
            return
        super().Select(item)
        if self.HasFlag(dv.DV_MULTIPLE):
            bisect.insort(self._selected, row)
            self._send(wx.EVT_LIST_ITEM_SELECTED, row)
        else:
            self._on_selection()

    def IsSelected(self, row):
        at = bisect.bisect_left(self._selected, row)
        return at < len(self._selected) and self._selected[at] == row

    def GetSelectedItemCount(self):
        return len(self._selected)

    def GetFirstSelected(self):
        return self.GetNextSelected(-1)

    def GetNextSelected(self, row):
        at = bisect.bisect_right(self._selected, row)
        return self._selected[at] if at < len(self._selected) else -1

    def HitTest(self, point):
        item, _column = super().HitTest(point)
        if item is None or not item.IsOk():
            return -1, wx.LIST_HITTEST_NOWHERE
        return self._rows.GetRow(item), wx.LIST_HITTEST_ONITEM

    # -- check boxes ---------------------------------------------------------

    def EnableCheckBoxes(self, enable=True):
        self._checked = [False] * len(self._texts)
        self.AppendToggleColumn(
            "", CHECK_COLUMN, mode=dv.DATAVIEW_CELL_ACTIVATABLE)
        return True

    def IsItemChecked(self, row):
        return self._checked[row]

    def CheckItem(self, row, check=True):
        if self._checked[row] != bool(check):
            self._checked[row] = bool(check)
            self._rows.RowChanged(row)
            self._send(wx.EVT_LIST_ITEM_CHECKED if check
                       else wx.EVT_LIST_ITEM_UNCHECKED, row)


ListCtrl = wx.ListCtrl if NATIVE else _GtkListCtrl


def restore_rows(control, keys, focused, selected):
    """Put focus and selection back on the rows they were on before a refill.

    *keys* names each row now in the list, *focused* is the key that had the
    focus and *selected* the keys that were selected.
    """
    for row, key in enumerate(keys):
        if key in selected:
            control.Select(row)
        if key == focused:
            control.Focus(row)

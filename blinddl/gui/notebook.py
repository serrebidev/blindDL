# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""wx.Notebook, with Ctrl+Tab and Ctrl+Shift+Tab on Linux as well.

Windows and macOS move between tabs with those keys themselves. GTK only
offers Ctrl+Page Down and Ctrl+Page Up.
"""

import wx

from .listctrl import NATIVE


class _GtkNotebook(wx.Notebook):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _on_char_hook(self, event):
        if event.GetKeyCode() != wx.WXK_TAB or not event.ControlDown():
            event.Skip()
            return
        # With the focus on the tabs a screen reader says which one is now
        # selected, and the next press works whatever the new page holds.
        self.SetFocus()
        self.AdvanceSelection(not event.ShiftDown())


Notebook = wx.Notebook if NATIVE else _GtkNotebook

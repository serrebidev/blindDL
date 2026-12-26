# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Keep the suite away from the real settings and the real browsers.

A test whose mock had gone stale once opened the developer's own browser and
exported their cookies into their own settings folder. Neither can be reached
from here now: the settings folder is a temporary one, and starting a browser
fails unless a test replaces ``_browser_exe`` itself.
"""

import atexit
import os
import shutil
import tempfile

_APP_DATA = tempfile.mkdtemp(prefix="blinddl-tests-")
atexit.register(shutil.rmtree, _APP_DATA, ignore_errors=True)
os.environ["BLINDDL_APP_DATA_DIR"] = _APP_DATA

import pytest

from blinddl import browser_session


@pytest.fixture(autouse=True)
def _no_real_browser(monkeypatch):
    # Both ways in: attaching to a browser that is already open, and starting one.
    monkeypatch.setattr(browser_session, "_live_endpoint", lambda _path: None)
    monkeypatch.setattr(browser_session, "_browser_exe", lambda _key: None)

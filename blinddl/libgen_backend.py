# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Library Genesis transport: the fingerprint-checked client and resolver.

LibGen's mirrors sit behind Cloudflare-style fingerprint checks that plain
requests cannot pass, so curl_cffi does the talking, presenting a current
browser. It is already a blindDL dependency for the adult providers. The
same transport serves Memory of the World's search, whose plain requests
get a 403.

This module used to be the Anna's Archive backend. Anna's Archive shut
down in December 2026 and warned that impersonator sites would follow, so
blindDL no longer searches it or sends anyone there; what remains here is
only the LibGen half of that cascade, which Library Genesis rows (and book
rows saved under Anna's Archive's name by older versions) resolve through.
"""

from __future__ import annotations

import html
import re

# LibGen mirrors serve the same MD5-addressed catalog behind different names.
LIBGEN_MIRRORS = (
    "https://libgen.li",
    "https://libgen.vg",
    "https://libgen.bz",
    "https://libgen.gl",
    "https://libgen.la",
)
# The fingerprint curl_cffi presents. The mirrors reject anything that does
# not look like a current browser.
IMPERSONATE = "chrome"
HTTP_TIMEOUT_S = 25
DOWNLOAD_TIMEOUT_S = 300

_LIBGEN_KEY_RE = re.compile(
    r'href="(get\.php\?md5=[0-9a-f]{32}&(?:amp;)?key=[A-Za-z0-9]+)"')


def _requests():
    """curl_cffi's requests, imported late so a missing install is survivable."""
    from curl_cffi import requests as curl_requests

    return curl_requests


def _get(url, **kwargs):
    kwargs.setdefault("impersonate", IMPERSONATE)
    kwargs.setdefault("timeout", HTTP_TIMEOUT_S)
    return _requests().get(url, **kwargs)


def libgen_download_url(md5, timeout=HTTP_TIMEOUT_S):
    """Resolve an MD5 to LibGen's keyed, single-use download link."""
    for mirror in LIBGEN_MIRRORS:
        try:
            response = _get(f"{mirror}/ads.php", params={"md5": md5},
                            timeout=timeout)
        except Exception:  # noqa: BLE001 - try the next mirror
            continue
        if response.status_code != 200:
            continue
        match = _LIBGEN_KEY_RE.search(response.text)
        if match:
            return f"{mirror}/{html.unescape(match.group(1))}"
    return ""


def open_stream(url, timeout=DOWNLOAD_TIMEOUT_S):
    """Start a streamed GET for a resolved download URL."""
    return _get(url, timeout=timeout, allow_redirects=True,
                stream=True)

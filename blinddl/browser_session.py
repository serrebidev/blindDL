# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Capture a signed-in site session from the user's own browser over CDP.

A cookie-file export (see :mod:`blinddl.browser_cookies`) is enough for sites
that authenticate with cookies alone. OnlyFans and JustForFans do not: their
auth needs a value that lives in the page's ``localStorage`` (OnlyFans' ``bc``,
used as the ``x-bc`` header) or in the signed-in page itself (JustForFans'
numeric ``user_id``), which no cookie file can carry.

So this module drives the user's installed Chromium browser through the Chrome
DevTools Protocol, exactly as BlindFB imports a Facebook session: the browser
decrypts its own cookies -- including app-bound (v20) ones, with no elevation
-- and exposes its own ``localStorage`` and the live page. blindDL launches the
browser with remote debugging enabled (restoring ``Local State`` afterwards),
opens the site in a throwaway tab, reads the session, and closes the tab.

Chromium only: Firefox has no DevTools endpoint. The browser must be closed
first, because a running Chromium ignores a remote-debugging switch added
while it is live.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import sys
import time

from . import browser_cookies
from .app_bound import host_matches


class BrowserSessionError(RuntimeError):
    """The browser session could not be captured."""


# What talking to a browser that quits, hangs or answers oddly can raise.
# JSONDecodeError and UnicodeDecodeError are both ValueError.
_BROWSER_ERRORS = (BrowserSessionError, OSError, ValueError)


# -- minimal CDP WebSocket client -------------------------------------------
#
# CDP speaks JSON-RPC over a WebSocket on localhost with no TLS and no
# extensions, so a dependency-free client is a handshake plus RFC 6455
# framing. Kept here rather than pulling in websocket-client so the frozen
# build never depends on a transitively installed package.


def _recv_exactly(sock, count):
    chunks = []
    while count:
        chunk = sock.recv(count)
        if not chunk:
            raise BrowserSessionError("the browser closed the debugging connection")
        chunks.append(chunk)
        count -= len(chunk)
    return b"".join(chunks)


class _Cdp:
    """One WebSocket connection to a CDP endpoint (browser or page target)."""

    def __init__(self, host, port, path, timeout=30.0):
        self._id = 0
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(handshake.encode("ascii"))
        try:
            if b" 101 " not in self._read_handshake():
                raise BrowserSessionError(
                    "the browser refused the debugging handshake")
        except BaseException:
            self.close()
            raise

    def _read_handshake(self):
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise BrowserSessionError("the browser closed the debugging connection")
            data += chunk
        return data

    def _send_text(self, text):
        payload = text.encode("utf-8")
        header = bytearray([0x81])  # FIN + text opcode
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        mask = os.urandom(4)
        header += mask
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_message(self):
        """Return the next complete text message, answering pings in passing."""
        buffer = bytearray()
        while True:
            first, second = _recv_exactly(self._sock, 2)
            fin = first & 0x80
            opcode = first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", _recv_exactly(self._sock, 2))[0]
            elif length == 127:
                length = struct.unpack(">Q", _recv_exactly(self._sock, 8))[0]
            data = _recv_exactly(self._sock, length) if length else b""
            if opcode == 0x8:  # close
                raise BrowserSessionError("the browser closed the debugging connection")
            if opcode == 0x9:  # ping -> pong
                self._send_pong(data)
                continue
            if opcode == 0xA:  # pong
                continue
            buffer += data
            if fin:
                return buffer.decode("utf-8", errors="replace")

    def _send_pong(self, data):
        header = bytearray([0x8A, 0x80 | len(data)])
        mask = os.urandom(4)
        header += mask
        self._sock.sendall(
            bytes(header) + bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
        )

    def call(self, method, params=None, timeout=30.0):
        """Send one CDP command and return its ``result`` (events skipped)."""
        self._id += 1
        call_id = self._id
        self._send_text(json.dumps({"id": call_id, "method": method,
                                    "params": params or {}}))
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BrowserSessionError(f"{method} timed out")
            self._sock.settimeout(remaining)
            message = json.loads(self._recv_message())
            if message.get("id") != call_id:
                continue  # an event or another call's reply
            if "error" in message:
                raise BrowserSessionError(
                    f"{method} failed: {message['error'].get('message', message['error'])}")
            return message.get("result", {})

    def close(self):
        try:
            self._sock.close()
        except OSError:
            pass


# -- browser launch (ported from BlindFB's crates/core/src/browsers.rs) ------


def parse_active_port(text):
    """Port and ws path from a ``DevToolsActivePort`` file, or None."""
    lines = (text or "").splitlines()
    if not lines:
        return None
    try:
        port = int(lines[0].strip())
    except ValueError:
        return None
    path = lines[1].strip() if len(lines) > 1 else ""
    return port, path


def _profile_in_use(user_data_dir):
    """Whether a browser is running on this user-data dir."""
    if sys.platform in ("win32", "cygwin"):
        lock = os.path.join(user_data_dir, "lockfile")
        if not os.path.exists(lock):
            return False
        try:  # Chromium holds lockfile open for writing while it runs.
            handle = os.open(lock, os.O_RDWR)
        except OSError:
            return True
        os.close(handle)
        return False
    target = os.path.join(user_data_dir, "SingletonLock")
    try:
        link = os.readlink(target)
    except OSError:
        return False
    pid = link.rsplit("-", 1)[-1]
    if not pid.isdigit():
        return True
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _live_endpoint(user_data_dir):
    """A ``DevToolsActivePort`` whose socket still answers, or None."""
    try:
        with open(os.path.join(user_data_dir, "DevToolsActivePort"),
                  encoding="utf-8") as handle:
            parsed = parse_active_port(handle.read())
    except OSError:
        return None
    if not parsed:
        return None
    port, path = parsed
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return port, path
    except OSError:
        return None


def _enable_remote_debugging(user_data_dir):
    """Turn on remote debugging in ``Local State``; return the old setting."""
    return _set_remote_debugging(user_data_dir, True)


def _set_remote_debugging(user_data_dir, enabled):
    """Write the remote debugging setting (None removes it); return the old one."""
    path = os.path.join(user_data_dir, "Local State")
    with open(path, encoding="utf-8") as handle:
        state = json.load(handle)
    setting = state.setdefault("devtools", {}).setdefault("remote_debugging", {})
    previous = setting.pop("user-enabled", None)
    if enabled is not None:
        setting["user-enabled"] = enabled
    if previous != enabled:
        tmp = path + ".blinddl-tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        os.replace(tmp, path)
    return previous


def _restore_remote_debugging(user_data_dir, previous, seconds=15.0):
    """Put the user's own remote debugging setting back after a capture.

    The browser rewrites ``Local State`` from memory as it exits, so this has
    to wait for that. Only the one setting is changed: the rest of the file is
    the browser's, and may be newer than anything read before it started.
    """
    deadline = time.monotonic() + seconds
    while _profile_in_use(user_data_dir) and time.monotonic() < deadline:
        time.sleep(0.2)
    try:
        _set_remote_debugging(user_data_dir, previous)
    except (OSError, ValueError, AttributeError):
        pass


def _browser_exe(key):
    """The launchable executable for a Chromium browser key, or None.

    shortcut: stable channels of the common browsers only; a Beta/Nightly or
    an unusual install is left to the manual auth JSON. Add its path here if a
    user needs it.
    """
    if sys.platform in ("win32", "cygwin"):
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        table = {
            "chrome": [r"Google\Chrome\Application\chrome.exe"],
            "chromium": [r"Chromium\Application\chrome.exe"],
            "edge": [r"Microsoft\Edge\Application\msedge.exe"],
            "brave": [r"BraveSoftware\Brave-Browser\Application\brave.exe"],
            "vivaldi": [r"Vivaldi\Application\vivaldi.exe"],
        }
        for rel in table.get(key, []):
            for base in (pf, pf86, local):
                candidate = os.path.join(base, rel)
                if os.path.isfile(candidate):
                    return candidate
        return None
    if sys.platform == "darwin":
        table = {
            "chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "chromium": "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "edge": "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "brave": "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "vivaldi": "/Applications/Vivaldi.app/Contents/MacOS/Vivaldi",
        }
        candidate = table.get(key)
        return candidate if candidate and os.path.isfile(candidate) else None
    for name in {
        "chrome": ["google-chrome", "google-chrome-stable"],
        "chromium": ["chromium", "chromium-browser"],
        "edge": ["microsoft-edge", "microsoft-edge-stable"],
        "brave": ["brave-browser", "brave"],
        "vivaldi": ["vivaldi", "vivaldi-stable"],
    }.get(key, []):
        for directory in os.environ.get("PATH", "").split(os.pathsep):
            candidate = os.path.join(directory, name)
            if os.path.isfile(candidate):
                return candidate
    return None


def _wait_endpoint(user_data_dir, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        endpoint = _live_endpoint(user_data_dir)
        if endpoint:
            return endpoint
        time.sleep(0.4)
    return None


class _Browser:
    """A launched (or already-live) remote-debugging Chromium endpoint."""

    def __init__(self, host, port, path, user_data_dir, launched,
                 previous_setting=None):
        self.host = host
        self.port = port
        self.path = path
        self._user_data_dir = user_data_dir
        self._launched = launched
        self._previous_setting = previous_setting

    @property
    def endpoint(self):
        return self.host, self.port, self.path

    def close(self):
        if not self._launched:
            return
        try:  # ask the browser we started to quit, then undo our Local State edit
            browser = _Cdp(self.host, self.port, self.path, timeout=5.0)
            try:
                browser.call("Browser.close", timeout=5.0)
            finally:
                browser.close()
        except _BROWSER_ERRORS:
            pass
        _restore_remote_debugging(self._user_data_dir, self._previous_setting)


def _open_browser(label, key, user_data_dir):
    """Return a live ``_Browser`` for one install, launching it if needed."""
    live = _live_endpoint(user_data_dir)
    if live:
        return _Browser("127.0.0.1", live[0], live[1], user_data_dir, launched=False)
    if _profile_in_use(user_data_dir):
        raise BrowserSessionError(
            f"{label} is open. Close every {label} window (including one in the "
            "notification area) and try again.")
    exe = _browser_exe(key)
    if not exe:
        raise BrowserSessionError(f"could not find the {label} program to launch")
    previous = _enable_remote_debugging(user_data_dir)
    try:
        os.remove(os.path.join(user_data_dir, "DevToolsActivePort"))
    except OSError:
        pass
    try:
        subprocess.Popen(  # noqa: S603 - our own argument list, a known browser exe
            [exe, "--remote-debugging-port=0", "about:blank"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
    except OSError:
        _restore_remote_debugging(user_data_dir, previous)
        raise
    endpoint = _wait_endpoint(user_data_dir, 40)
    if not endpoint:
        # The browser may still be open, so do not wait long for it to exit.
        _restore_remote_debugging(user_data_dir, previous, seconds=2.0)
        raise BrowserSessionError(
            f"{label} did not offer a debugging endpoint. In its inspect page "
            "tick \"Allow remote debugging for this browser instance\", then retry.")
    return _Browser("127.0.0.1", endpoint[0], endpoint[1], user_data_dir,
                    launched=True, previous_setting=previous)


# -- reading one site's session ---------------------------------------------


def _read_site_session(browser, url, local_storage_keys):
    """Open ``url`` in a throwaway tab and read its cookies, UA and localStorage.

    Returns ``(cookies, user_agent, storage)`` where ``cookies`` is a
    ``{name: value}`` map (HttpOnly included), ``storage`` maps each requested
    localStorage key to its value or None. The tab is always closed.
    """
    host, port, path = browser.endpoint
    control = _Cdp(host, port, path)
    target_id = None
    page = None
    try:
        target_id = control.call("Target.createTarget", {"url": url})["targetId"]
        page = _Cdp(host, port, f"/devtools/page/{target_id}")
        page.call("Page.enable")
        page.call("Network.enable")
        _wait_for_load(page)
        cookies = {
            cookie["name"]: cookie["value"]
            for cookie in page.call("Network.getCookies", {"urls": [url]})
            .get("cookies", [])
        }
        script = "({ua: navigator.userAgent, store: {" + ", ".join(
            f"{json.dumps(name)}: window.localStorage.getItem({json.dumps(name)})"
            for name in local_storage_keys
        ) + "}})"
        evaluated = page.call(
            "Runtime.evaluate",
            {"expression": script, "returnByValue": True},
        ).get("result", {}).get("value") or {}
        storage = evaluated.get("store") or {}
        user_agent = evaluated.get("ua") or ""
        return cookies, user_agent, storage
    finally:
        if page is not None:
            page.close()
        if target_id is not None:
            try:
                control.call("Target.closeTarget", {"targetId": target_id})
            except _BROWSER_ERRORS:
                pass
        control.close()


def _wait_for_load(page, seconds=25.0):
    """Poll ``document.readyState`` until the page is interactive or timed out."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        state = page.call(
            "Runtime.evaluate",
            # A new tab starts on a blank page that is already "complete".
            {"expression": "location.href === 'about:blank' ? 'loading' : "
                           "document.readyState",
             "returnByValue": True},
        ).get("result", {}).get("value")
        if state in ("interactive", "complete"):
            return
        time.sleep(0.5)


def _cookie_header(cookies):
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


def _all_cookies(browser):
    """Every cookie the browser holds, decrypted by the browser itself."""
    host, port, path = browser.endpoint
    control = _Cdp(host, port, path)
    try:
        return control.call("Storage.getCookies").get("cookies", [])
    finally:
        control.close()


def _write_netscape(cookies, dest_path):
    """Write CDP cookies to a Netscape cookies.txt. True when any were written."""
    lines = ["# Netscape HTTP Cookie File", ""]
    for cookie in cookies:
        host = cookie.get("domain") or ""
        if not host:
            continue
        include_subdomains = "TRUE" if host.startswith(".") else "FALSE"
        expires = cookie.get("expires")
        # CDP gives Unix seconds, -1 for a session cookie; Netscape wants 0 then.
        expires_s = "0" if expires is None or expires < 0 else str(int(expires))
        field_host = f"#HttpOnly_{host}" if cookie.get("httpOnly") else host
        lines.append("\t".join([
            field_host, include_subdomains, cookie.get("path") or "/",
            "TRUE" if cookie.get("secure") else "FALSE", expires_s,
            cookie.get("name", ""), cookie.get("value", ""),
        ]))
    if len(lines) == 2:
        return False
    _write_private(dest_path, "\n".join(lines) + "\n")
    return True


def _write_private(path, text):
    """Write *text* to a file only this user can read, replacing any old one."""
    tmp = path + ".tmp"
    try:
        os.remove(tmp)  # an old one keeps whatever permissions it had
    except OSError:
        pass
    descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(tmp, path)


# -- the per-browser loop shared by every capture ---------------------------


class _Skip(Exception):
    """One browser could not supply what was asked; try the next."""


def _chromium_candidates(preferred):
    """``(label, key, user_data_dir)`` for signed-in Chromium installs.

    Reuses :mod:`blinddl.browser_cookies` enumeration, drops Firefox (no CDP)
    and installs with no cookie store, and honours a preferred browser.
    """
    out = []
    seen = set()
    for label, key, _profile, user_data_dir in browser_cookies.candidate_browsers(
            preferred):
        if key == "firefox" or not user_data_dir or user_data_dir in seen:
            continue
        if not os.path.isfile(os.path.join(user_data_dir, "Local State")):
            continue
        seen.add(user_data_dir)
        out.append((label, key, user_data_dir))
    return out


def _capture(what, read, preferred):
    """Open each Chromium browser in turn and return ``read(browser, label)``.

    ``read`` returns the captured value, or raises :class:`_Skip` (this browser
    lacks it) or :class:`BrowserSessionError`. The browser is always closed.
    When none works, raises :class:`BrowserSessionError` naming each failure.
    """
    candidates = _chromium_candidates(preferred)
    if not candidates:
        raise BrowserSessionError(
            "No supported Chromium browser (Chrome, Edge, Brave, Chromium or "
            "Vivaldi) was found to read. Sign in to the site in one of those.")
    errors = []
    for label, key, user_data_dir in candidates:
        try:
            browser = _open_browser(label, key, user_data_dir)
        except _BROWSER_ERRORS as exc:
            errors.append(f"{label}: {exc}")
            continue
        note = None
        result = None
        try:
            result = read(browser, label)
        except (_Skip, *_BROWSER_ERRORS) as exc:
            note = str(exc)
        finally:
            browser.close()
        if note is None:
            return result
        errors.append(f"{label}: {note}")
    raise BrowserSessionError(
        f"Could not read {what} from any browser:\n\n" + "\n".join(errors))


# -- public captures ---------------------------------------------------------


def export_cookies(dest_path, preferred=None, needs=None, why=None):
    """Write a Netscape cookies.txt from the first signed-in browser.

    ``needs`` is an optional ``callable({name: value, ...}) -> bool`` the jar
    must satisfy; ``why`` is the note recorded when it does not. Returns the
    browser label. Raises :class:`BrowserSessionError` when none qualifies.
    The browser decrypts its own cookies, so app-bound (v20) rows are read
    with no elevation.
    """
    def read(browser, label):
        cookies = _all_cookies(browser)
        if not cookies:
            raise _Skip("no cookies found")
        if needs is not None and not needs(
                {c.get("name"): c.get("value") for c in cookies}):
            raise _Skip(why or "missing the required cookie")
        if not _write_netscape(cookies, dest_path):
            raise _Skip("no cookies found")
        return label

    return _capture("cookies", read, preferred)


def export_apple_music_cookies(dest_path, preferred=None):
    """Write Apple Music cookies.txt, keeping only a jar with a media-user-token."""
    return export_cookies(
        dest_path, preferred=preferred,
        needs=lambda jar: bool(jar.get("media-user-token")),
        why="no media-user-token (sign in to music.apple.com in this browser)")


def extract_cookie_value(name, domains, preferred=None):
    """Return ``(value, label)`` for the first browser holding ``name``.

    ``domains`` are domain suffixes matched against each cookie's domain.
    Used for single-token sign-ins like Deezer's ``arl``.
    """
    def read(browser, label):
        for cookie in _all_cookies(browser):
            if cookie.get("name") == name and host_matches(
                    cookie.get("domain"), domains):
                return cookie.get("value"), label
        raise _Skip(f"no {name} cookie for {', '.join(domains)}")

    return _capture(f"the {name} cookie", read, preferred)


# -- creator sites that also need localStorage -------------------------------

# For each provider: the site to open, which cookies prove a sign-in, and any
# localStorage key the auth JSON needs.
# JustForFans is deliberately absent: its auth JSON needs the numeric
# ``user_id`` from the signed-in site's getPost.php request, which is not in a
# cookie or localStorage, so it cannot be captured reliably over CDP yet.
_SITES = {
    "onlyfans": {
        "label": "OnlyFans",
        "url": "https://onlyfans.com/",
        "require_cookies": ("auth_id", "sess"),
        "local_storage": ("bc",),
    },
}


def export_creator_auth(provider, preferred=None):
    """Capture a creator-site auth dict from the user's signed-in browser.

    Returns a dict in the shape :mod:`blinddl.creator_backend` expects, plus
    ``"_label"`` (the browser used). Raises :class:`BrowserSessionError` when
    no browser holds a signed-in session.
    """
    site = _SITES.get(provider)
    if site is None:
        raise BrowserSessionError(
            f"browser capture is not supported for {provider}; enter its auth "
            "JSON by hand")

    def read(browser, label):
        cookies, user_agent, storage = _read_site_session(
            browser, site["url"], site["local_storage"])
        missing = [name for name in site["require_cookies"] if not cookies.get(name)]
        if missing:
            raise _Skip(
                f"not signed in to {site['label']} (missing {', '.join(missing)})")
        auth = _build_auth(provider, cookies, user_agent, storage)
        if auth is None:
            raise _Skip("signed in, but a required value could not be read")
        auth["_label"] = label
        return auth

    return _capture(f"a signed-in {site['label']} session", read, preferred)


def _build_auth(provider, cookies, user_agent, storage):
    """Assemble the provider's auth dict, or None when a required field is absent."""
    # Only OnlyFans is wired (see _SITES); its header x-bc is localStorage 'bc'.
    bc = storage.get("bc")
    if not bc:
        return None
    return {
        "cookie": _cookie_header(cookies),
        "x_bc": bc,
        "user_agent": user_agent,
    }


def write_auth_file(auth, path):
    """Write an auth dict (minus the private ``_label``) to ``path`` as JSON."""
    payload = {key: value for key, value in auth.items() if not key.startswith("_")}
    _write_private(path, json.dumps(payload, indent=2))

# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

import base64
import hashlib
import json
import os
import socket
import struct
import tempfile
import threading
import unittest

from blinddl import browser_session
from blinddl.browser_session import _Cdp

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _server_frame(text):
    """Server-to-client frame: FIN + text, never masked, any length."""
    payload = text.encode("utf-8")
    header = bytearray([0x81])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header += struct.pack(">H", length)
    else:
        header.append(127)
        header += struct.pack(">Q", length)
    return bytes(header) + payload


def _read_client_frame(conn):
    """Read one masked client frame and return the decoded text."""
    first = conn.recv(1)[0]
    assert first & 0x80  # FIN (our client never fragments)
    opcode = first & 0x0F
    second = conn.recv(1)[0]
    assert second & 0x80  # client frames must be masked
    length = second & 0x7F
    if length == 126:
        length = struct.unpack(">H", _recv(conn, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", _recv(conn, 8))[0]
    mask = _recv(conn, 4)
    data = _recv(conn, length)
    unmasked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return opcode, unmasked.decode("utf-8")


def _recv(conn, count):
    out = b""
    while len(out) < count:
        out += conn.recv(count - len(out))
    return out


class _FakeCdpServer:
    """A one-connection CDP endpoint that replies to each call via ``handler``.

    ``handler(method, params) -> result`` builds the JSON-RPC result. The
    server can also inject frames (e.g. an event with no id) before the reply.
    """

    def __init__(self, handler, pre_reply=None):
        self._handler = handler
        self._pre_reply = pre_reply or (lambda method: [])
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self.port = self._listener.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        conn, _ = self._listener.accept()
        with conn:
            request = b""
            while b"\r\n\r\n" not in request:
                request += conn.recv(4096)
            key = ""
            for line in request.decode("latin-1").splitlines():
                if line.lower().startswith("sec-websocket-key:"):
                    key = line.split(":", 1)[1].strip()
            accept = base64.b64encode(
                hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()
            ).decode("ascii")
            conn.sendall(
                b"HTTP/1.1 101 Switching Protocols\r\n"
                b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                b"Sec-WebSocket-Accept: " + accept.encode("ascii") + b"\r\n\r\n"
            )
            while True:
                try:
                    opcode, text = _read_client_frame(conn)
                except (IndexError, ConnectionError, OSError):
                    return
                if opcode == 0x8:
                    return
                message = json.loads(text)
                for extra in self._pre_reply(message["method"]):
                    conn.sendall(_server_frame(json.dumps(extra)))
                result = self._handler(message["method"], message.get("params", {}))
                conn.sendall(_server_frame(json.dumps(
                    {"id": message["id"], "result": result})))


class CdpClientTests(unittest.TestCase):
    def test_round_trip_small(self):
        server = _FakeCdpServer(lambda method, params: {"echo": params})
        client = _Cdp("127.0.0.1", server.port, "/devtools/browser/x")
        try:
            result = client.call("Test.ping", {"a": 1})
        finally:
            client.close()
        self.assertEqual(result, {"echo": {"a": 1}})

    def test_large_payload_and_leading_event(self):
        # A payload past 65536 exercises the 64-bit length path; an event with
        # no matching id must be skipped, not mistaken for the reply.
        big = "x" * 70000

        def handler(method, params):
            return {"big": big}

        server = _FakeCdpServer(
            handler, pre_reply=lambda method: [{"method": "Some.event"}])
        client = _Cdp("127.0.0.1", server.port, "/devtools/browser/x")
        try:
            result = client.call("Test.big")
        finally:
            client.close()
        self.assertEqual(result["big"], big)

    def test_error_becomes_exception(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]

        def serve():
            conn, _ = server.accept()
            with conn:
                request = b""
                while b"\r\n\r\n" not in request:
                    request += conn.recv(4096)
                key = next(line.split(":", 1)[1].strip()
                           for line in request.decode("latin-1").splitlines()
                           if line.lower().startswith("sec-websocket-key:"))
                accept = base64.b64encode(
                    hashlib.sha1((key + _WS_GUID).encode()).digest()).decode()
                conn.sendall(
                    b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                    b"Connection: Upgrade\r\nSec-WebSocket-Accept: "
                    + accept.encode() + b"\r\n\r\n")
                opcode, text = _read_client_frame(conn)
                mid = json.loads(text)["id"]
                conn.sendall(_server_frame(json.dumps(
                    {"id": mid, "error": {"message": "nope"}})))

        threading.Thread(target=serve, daemon=True).start()
        client = _Cdp("127.0.0.1", port, "/devtools/browser/x")
        try:
            with self.assertRaises(browser_session.BrowserSessionError):
                client.call("Test.fail")
        finally:
            client.close()


class HelperTests(unittest.TestCase):
    def test_parse_active_port(self):
        self.assertEqual(
            browser_session.parse_active_port("54321\n/devtools/browser/abc"),
            (54321, "/devtools/browser/abc"))
        self.assertEqual(browser_session.parse_active_port("54321"), (54321, ""))
        self.assertIsNone(browser_session.parse_active_port(""))
        self.assertIsNone(browser_session.parse_active_port("not-a-port\n/x"))

    def test_build_auth_onlyfans(self):
        auth = browser_session._build_auth(
            "onlyfans",
            {"auth_id": "1", "sess": "s", "other": "o"},
            "UA/1.0",
            {"bc": "thebc"})
        self.assertEqual(auth["x_bc"], "thebc")
        self.assertEqual(auth["user_agent"], "UA/1.0")
        self.assertIn("auth_id=1", auth["cookie"])
        self.assertIn("sess=s", auth["cookie"])

    def test_build_auth_requires_bc(self):
        self.assertIsNone(browser_session._build_auth(
            "onlyfans", {"auth_id": "1", "sess": "s"}, "UA", {"bc": None}))

    def test_write_auth_file_strips_private_keys(self):
        auth = {"cookie": "auth_id=1; sess=s", "x_bc": "b",
                "user_agent": "UA", "_label": "Chrome"}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "onlyfans_auth.json")
            browser_session.write_auth_file(auth, path)
            with open(path, encoding="utf-8") as handle:
                written = json.load(handle)
        self.assertNotIn("_label", written)
        self.assertEqual(written["x_bc"], "b")

    def test_written_auth_satisfies_creator_backend(self):
        # The file this module writes must pass creator_backend's own loader.
        from blinddl import creator_backend

        auth = browser_session._build_auth(
            "onlyfans",
            {"auth_id": "99", "sess": "abc"},
            "UA/2.0",
            {"bc": "bcval"})
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "onlyfans_auth.json")
            browser_session.write_auth_file(auth, path)
            loaded = creator_backend._onlyfans_auth(path)
        self.assertEqual(loaded["x_bc"], "bcval")
        self.assertEqual(loaded["user_agent"], "UA/2.0")
        self.assertEqual(loaded["cookies"]["auth_id"], "99")
        self.assertEqual(loaded["cookies"]["sess"], "abc")


class _FakeBrowser:
    endpoint = ("127.0.0.1", 0, "/devtools/browser/x")

    def close(self):
        pass


def _patch_one_browser(cookies):
    """Patch the capture loop to offer one browser whose cookies are ``cookies``."""
    from unittest import mock

    return (
        mock.patch.object(browser_session, "_chromium_candidates",
                          return_value=[("Chrome", "chrome", r"C:\u")]),
        mock.patch.object(browser_session, "_open_browser",
                          return_value=_FakeBrowser()),
        mock.patch.object(browser_session, "_all_cookies", return_value=cookies),
    )


class NetscapeTests(unittest.TestCase):
    def test_write_and_reload(self):
        import http.cookiejar

        cookies = [
            {"domain": ".youtube.com", "name": "SID", "value": "a",
             "path": "/", "expires": 2000000000, "secure": True, "httpOnly": True},
            {"domain": "music.apple.com", "name": "x", "value": "b",
             "path": "/", "expires": -1, "secure": False, "httpOnly": False},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cookies.txt")
            self.assertTrue(browser_session._write_netscape(cookies, path))
            jar = http.cookiejar.MozillaCookieJar(path)
            jar.load(ignore_discard=True, ignore_expires=True)
            names = {c.name for c in jar}
        self.assertEqual(names, {"SID", "x"})

    def test_empty_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cookies.txt")
            self.assertFalse(browser_session._write_netscape([], path))
            self.assertFalse(os.path.exists(path))


class CdpCaptureTests(unittest.TestCase):
    def test_export_cookies(self):
        patches = _patch_one_browser([
            {"domain": ".site.com", "name": "a", "value": "1", "path": "/",
             "expires": 0, "secure": False, "httpOnly": False}])
        with patches[0], patches[1], patches[2], tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.txt")
            label = browser_session.export_cookies(path)
            self.assertEqual(label, "Chrome")
            self.assertTrue(os.path.isfile(path))

    def test_apple_music_requires_token(self):
        patches = _patch_one_browser([
            {"domain": ".site.com", "name": "a", "value": "1", "path": "/",
             "expires": 0, "secure": False, "httpOnly": False}])
        with patches[0], patches[1], patches[2], tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(browser_session.BrowserSessionError):
                browser_session.export_apple_music_cookies(os.path.join(tmp, "c.txt"))

    def test_apple_music_with_token(self):
        patches = _patch_one_browser([
            {"domain": "music.apple.com", "name": "media-user-token",
             "value": "tok", "path": "/", "expires": 0, "secure": True,
             "httpOnly": False}])
        with patches[0], patches[1], patches[2], tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.txt")
            self.assertEqual(
                browser_session.export_apple_music_cookies(path), "Chrome")

    def test_extract_cookie_value(self):
        patches = _patch_one_browser([
            {"domain": ".deezer.com", "name": "arl", "value": "theARL",
             "path": "/", "expires": 0, "secure": True, "httpOnly": True}])
        with patches[0], patches[1], patches[2]:
            value, label = browser_session.extract_cookie_value("arl", ["deezer.com"])
        self.assertEqual((value, label), ("theARL", "Chrome"))

    def test_extract_cookie_value_absent(self):
        patches = _patch_one_browser([
            {"domain": ".other.com", "name": "x", "value": "y", "path": "/",
             "expires": 0, "secure": False, "httpOnly": False}])
        with patches[0], patches[1], patches[2]:
            with self.assertRaises(browser_session.BrowserSessionError):
                browser_session.extract_cookie_value("arl", ["deezer.com"])


if __name__ == "__main__":
    unittest.main()

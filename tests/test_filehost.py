# SPDX-License-Identifier: MIT
import base64
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from blinddl import filehost_backend as hosts
from blinddl import mega_backend as mega


def response(data, **headers):
    result = requests.Response()
    result.status_code = 200
    result.raw = io.BytesIO(data)
    result.headers.update(headers)
    return result


class FileHostTests(unittest.TestCase):
    def test_icerbox_free_download(self):
        url = "https://www.icerbox.com/Ab1Cd2Ef/Example%20file.txt?share=1"
        items, title = hosts.inspect_url(url)
        self.assertEqual(title, "Example file.txt")
        self.assertIsNone(hosts.inspect_url("https://icerbox.com/premium"))
        self.assertIsNone(hosts.inspect_url("https://icerbox.com.evil/Ab1Cd2Ef"))
        metadata = response(
            b'{"data":{"id":"Ab1Cd2Ef","name":"notes.txt","status":"active","free_available":true}}'
        )
        event = Mock()
        event.wait.return_value = event.is_set.return_value = False
        with (
            patch.object(
                requests.Session, "get", side_effect=[metadata, response(b"notes")]
            ) as get,
            patch.object(
                requests.Session,
                "post",
                side_effect=[
                    response(b'{"wait":"30","recaptcha_public":null}'),
                    response(b'{"url":"https://cdn.icerbox.com/file"}'),
                ],
            ) as post,
            tempfile.TemporaryDirectory() as folder,
        ):
            saved = hosts.download(items[0], folder, Mock(), event)
            self.assertEqual(saved.name, "notes.txt")
            self.assertEqual(saved.read_bytes(), b"notes")
        event.wait.assert_called_once_with(31)
        self.assertEqual(get.call_args.args[0], "https://cdn.icerbox.com/file")
        self.assertEqual(post.call_count, 2)
        for step, call in enumerate(post.call_args_list, 1):
            self.assertEqual(call.args[0], f"https://icerbox.com/api/v1/dl/free/step{step}")
            self.assertEqual(call.kwargs["json"], {"file": "Ab1Cd2Ef"})

    def test_icerbox_restrictions_and_cancellation(self):
        items, _ = hosts.inspect_url("https://icerbox.com/Ab1Cd2Ef")
        session = Mock(headers={})
        info = {"id": "Ab1Cd2Ef", "status": "active", "free_available": False}
        session.get.return_value.json.return_value = {"data": info}
        with self.assertRaisesRegex(ValueError, "premium"):
            hosts._resolve(session, items[0])
        session.post.assert_not_called()
        info["free_available"] = True
        session.post.return_value.json.return_value = {"recaptcha_public": "key"}
        with self.assertRaisesRegex(ValueError, "CAPTCHA"):
            hosts._resolve(session, items[0])
        event = threading.Event()
        event.set()
        session.post.return_value.json.return_value = {"wait": 60}
        with self.assertRaises(InterruptedError):
            hosts._resolve(session, items[0], event)
        self.assertEqual(session.post.call_count, 2)

    def test_public_shares(self):
        for url, expected in [
            (
                "https://www.dropbox.com/scl/fi/x/a.zip?rlkey=k&dl=0",
                "https://www.dropbox.com/scl/fi/x/a.zip?rlkey=k&dl=1",
            ),
            (
                "https://pixeldrain.com/u/xyz",
                "https://pixeldrain.com/api/file/xyz?download",
            ),
            (
                "https://drive.google.com/file/d/abc/view",
                "https://drive.usercontent.google.com/download?id=abc&export=download",
            ),
            ("https://1drv.ms/u/abc", "https://1drv.ms/u/abc?download=1"),
        ]:
            with self.subTest(url=url):
                items, _ = hosts.inspect_url(url)
                self.assertEqual(hosts._resolve(None, items[0]), expected)
        self.assertIsNone(hosts.inspect_url("https://mega.nz.example/file/id"))
        self.assertIsNone(hosts.inspect_url("https://example.org/track.mp3"))

    def test_opendrive_file_and_direct_links(self):
        page = response(
            b'<title>Notes.txt - OpenDrive</title><a href="/download/abc_1"></a>'
        )
        page.url = "https://od.lk/f/abc_1"
        with (
            patch.object(
                requests.Session, "get", side_effect=[page, response(b"notes")]
            ),
            tempfile.TemporaryDirectory() as folder,
        ):
            items, title = hosts.inspect_url("https://www.opendrive.com/files?abc_1")
            self.assertEqual(title, "Notes.txt")
            path = hosts.download(items[0], folder, Mock(), threading.Event())
            self.assertEqual(path.read_bytes(), b"notes")
        url = "https://od.lk/d/abc_1/Some%20Notes.txt"
        self.assertEqual(
            hosts.inspect_url(url),
            ([{"title": "Some Notes.txt", "url": url}], "Some Notes.txt"),
        )
        self.assertIsNone(hosts.inspect_url("https://od.lk.example/f/abc_1"))

    def test_opendrive_folder_pages_and_subfolders(self):
        def file(name):
            return {
                "Name": name,
                "Size": "17",
                "DownloadLink": f"https://od.lk/d/{name}/{name}",
            }

        def listing(name, filename, total, children=()):
            return response(
                json.dumps(
                    {
                        "Name": name,
                        "Files": [file(filename)],
                        "TotalFiles": total,
                        "Folders": children,
                    }
                ).encode()
            )

        with (
            patch.object(
                requests.Session,
                "get",
                side_effect=[
                    response(b'<div data-csrftoken="sample"></div>') for _ in range(2)
                ],
            ),
            patch.object(
                requests.Session,
                "post",
                side_effect=[
                    listing(
                        "Root",
                        "one",
                        2,
                        [{"Name": "Sub", "Link": "https://od.lk/fl/child"}],
                    ),
                    listing("Root", "two", 2),
                    listing("Sub", "three", 1),
                ],
            ) as post,
        ):
            rows, title = hosts.inspect_url("https://od.lk/fl/root")
        self.assertEqual(title, "Root")
        self.assertEqual([row["title"] for row in rows], ["one", "two", "three"])
        self.assertEqual(rows[-1]["folders"], ["Sub"])
        self.assertEqual(
            [c.kwargs["data"]["offset"] for c in post.call_args_list], [0, 1, 0]
        )

    def test_opendrive_unavailable(self):
        with (
            patch.object(
                requests.Session, "get", return_value=response(b"<p>Private</p>")
            ),
            self.assertRaisesRegex(ValueError, "unavailable"),
        ):
            hosts.inspect_url("https://od.lk/f/private")

    def test_hotlink_public_form(self):
        session = Mock(headers={})
        session.get.return_value = response(
            b'<form name="F1"><input type="hidden" name="op" value="download1">'
            b'<input type="submit" name="method_premium" value="Premium"></form>'
            b'<span class="seconds"><b>3</b></span>'
        )
        session.post.return_value = response(
            b'<a href="https://fs12.hotlink.cc/file.zip">Download</a>'
        )
        items, _ = hosts.inspect_url("https://hotlink.cc/example")
        event = Mock()
        event.wait.return_value = False
        self.assertEqual(
            hosts._resolve(session, items[0], event), "https://fs12.hotlink.cc/file.zip"
        )
        event.wait.assert_called_once_with(4)
        self.assertEqual(session.post.call_args.kwargs["data"], {"op": "download1"})
        session.get.return_value = response(b'<div class="g-recaptcha"></div>')
        with self.assertRaisesRegex(ValueError, "CAPTCHA"):
            hosts._resolve(session, items[0], event)

    def test_public_forms_stream_without_requesting_the_file_twice(self):
        items, _ = hosts.inspect_url("https://katfile.com/abcdefghijkl/file.zip")
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(
                requests.Session,
                "get",
                return_value=response(
                    b'<form><input name="op" type="hidden" value="download2"></form>'
                ),
            ) as get,
            patch.object(
                requests.Session,
                "post",
                return_value=response(b"abc", **{"Content-Type": "application/zip"}),
            ),
        ):
            saved = hosts.download(items[0], folder, Mock(), threading.Event())
            self.assertEqual(saved.read_bytes(), b"abc")
            get.assert_called_once()

    def test_public_page_links(self):
        for host, html in [
            ("solidfiles.com", b'{"downloadUrl":"https://cdn.example/file"}'),
            ("4shared.com", b'<input name="d3link" value="https://cdn.example/file">'),
            (
                "data.hu",
                b'<div class="download_box_button"><a href="https://cdn.example/file"></a></div>',
            ),
        ]:
            with self.subTest(host=host):
                session = Mock(headers={})
                session.get.return_value = response(html)
                items, _ = hosts.inspect_url(f"https://{host}/id")
                self.assertEqual(
                    hosts._resolve(session, items[0]), "https://cdn.example/file"
                )

    def test_mediafire_folder(self):
        session = Mock(headers={})
        session.get.return_value.json.side_effect = [
            {
                "response": {
                    "folder_content": {
                        "files": [
                            {"filename": "example.bin", "quickkey": "abc", "size": "3"}
                        ]
                    }
                }
            },
            {"response": {"folder_content": {"folders": []}}},
        ]
        with patch.object(requests, "Session") as factory:
            factory.return_value.__enter__.return_value = session
            items, title = hosts.inspect_url("https://mediafire.com/folder/123/Example")
        self.assertEqual(title, "Example")
        self.assertEqual(items[0]["size"], 3)
        session.get.return_value.content = (
            b'<a id="downloadButton" href="https://cdn.example/example.bin">'
        )
        self.assertEqual(
            hosts._resolve(session, items[0]), "https://cdn.example/example.bin"
        )

    def test_stream_collision_and_cancel(self):
        item = {"url": "https://example.org/a.zip", "title": "a.zip"}
        event = threading.Event()
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(requests.Session, "get") as get,
        ):
            get.side_effect = [
                response(b"abc"),
                response(b"def"),
                response(b"ghi"),
                response(b"login", **{"Content-Type": "text/html"}),
            ]
            progress = Mock()
            first = hosts.download(item, folder, progress, event)
            second = hosts.download(item, folder, progress, event)
            self.assertEqual(first.read_bytes(), b"abc")
            self.assertEqual(second.read_bytes(), b"def")
            event.set()
            with self.assertRaises(InterruptedError):
                hosts.download(item, folder, progress, event)
            event.clear()
            with self.assertRaisesRegex(ValueError, "web page"):
                hosts.download(item, folder, progress, event)
            self.assertEqual(set(Path(folder).iterdir()), {first, second})

    def test_mega_nested_selection_uses_root_share_key(self):
        def encode(data):
            return base64.urlsafe_b64encode(data).decode().rstrip("=")

        key = bytes(16)
        encrypted = encode(mega.AES.new(key, mega.AES.MODE_ECB).encrypt(key))

        def node(ident, parent, folder):
            return {
                "h": ident,
                "p": parent,
                "t": folder,
                "s": 3,
                "a": ident,
                "k": f"rootnode:{encrypted}/otherkey:invalid",
            }

        nodes = [
            node("rootnode", "", 1),
            node("childdir", "rootnode", 1),
            node("inside01", "childdir", 0),
            node("outside1", "rootnode", 0),
        ]
        url = "https://mega.nz/folder/publicid#" + encode(key)
        with (
            patch.object(mega, "_api", return_value={"f": nodes}),
            patch.object(mega, "_name", side_effect=lambda attrs, key: attrs),
        ):
            items, title = hosts.inspect_url(url)
            self.assertEqual(title, "rootnode")
            self.assertEqual(items[0]["folders"], ["childdir"])
            items, title = hosts.inspect_url(url + "/folder/childdir")
            self.assertEqual(title, "childdir")
            self.assertEqual([row["handle"] for row in items], ["inside01"])
            self.assertEqual(items[0]["folders"], [])

    def test_mega_rejects_bad_key_and_corrupt_file(self):
        with self.assertRaises(ValueError):
            hosts.inspect_url("https://mega.nz/folder/abcdefgh")
        item = {
            "size": 3,
            "key": base64.urlsafe_b64encode(bytes(32)).decode(),
            "handle": "abcdefgh",
            "title": "data.bin",
        }
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(mega, "file_url", return_value="https://example.org"),
            patch.object(requests.Session, "get", return_value=response(b"abc")),
        ):
            with self.assertRaisesRegex(ValueError, "integrity"):
                hosts.download(item, folder, Mock(), threading.Event())
            self.assertFalse(list(Path(folder).iterdir()))

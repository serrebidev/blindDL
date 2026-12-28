# SPDX-License-Identifier: MIT
"""Public MEGA shares. Only the public handle goes to the API."""

import base64
import json
import re
from itertools import count
from urllib.parse import urlsplit

import requests
from Crypto.Cipher import AES
from Crypto.Util.strxor import strxor

_ids = count(1)


def _decode(value):
    return base64.urlsafe_b64decode(value + "==")


def _api(command, folder=""):
    params = {"id": next(_ids)}
    if folder:
        params["n"] = folder
    response = requests.post(
        "https://g.api.mega.co.nz/cs", params=params, json=[command], timeout=30
    )
    response.raise_for_status()
    result = response.json()
    if isinstance(result, list):
        result = result[0]
    if isinstance(result, int) and result < 0:
        raise RuntimeError(
            {-9: "MEGA share unavailable.", -17: "MEGA transfer quota exceeded."}.get(
                result, f"MEGA error {result}."
            )
        )
    return result


def _key(raw):
    return raw if len(raw) == 16 else strxor(raw[:16], raw[16:])


def _name(attrs, raw):
    data = AES.new(_key(raw), AES.MODE_CBC, bytes(16)).decrypt(_decode(attrs))
    if not data.startswith(b"MEGA{"):
        raise ValueError("Invalid MEGA decryption key.")
    return json.loads(data[4:].rstrip(b"\0"))["n"]


def inspect_url(url):
    parts = urlsplit(url)
    link = parts.path.rstrip("/") + "#" + parts.fragment
    link = link.replace("#F!", "/folder/").replace("#!", "/file/").replace("!", "#")
    match = re.fullmatch(
        r"/(file|folder)/([\w-]{8})#([\w-]+)(?:/(file|folder)/([\w-]{8}))?", link
    )
    if not match:
        raise ValueError("Paste the complete MEGA link including its # key.")
    kind, handle, key, selection, target = match.groups()
    raw = _decode(key)
    if kind == "file" and len(raw) == 32:
        info = _api({"a": "g", "p": handle})
        title = _name(info["at"], raw)
        return [
            {"title": title, "handle": handle, "key": key, "size": info["s"]}
        ], title
    if kind != "folder" or len(raw) != 16:
        raise ValueError("Invalid MEGA key length.")
    cipher = AES.new(raw, AES.MODE_ECB)
    nodes = _api({"a": "f", "c": 1, "r": 1}, handle)["f"]
    by_id = {node["h"]: node for node in nodes}
    root = next(node["h"] for node in nodes if node.get("p") not in by_id)
    names = {}
    files = []
    for ident, node in by_id.items():
        keys = dict(entry.split(":", 1) for entry in node["k"].split("/"))
        secret = cipher.decrypt(_decode(keys[root]))
        names[ident] = _name(node["a"], secret)
        if not node["t"] and (selection != "file" or ident == target):
            files.append(
                {
                    "title": names[ident],
                    "handle": ident,
                    "folder": handle,
                    "size": node["s"],
                    "key": base64.urlsafe_b64encode(secret).decode(),
                }
            )
    base = target if selection == "folder" else root
    selected = []
    for item in files:
        parent = by_id[item["handle"]].get("p")
        seen = set()
        folders = []
        while parent != base and parent in by_id and parent not in seen:
            seen.add(parent)
            folders.append(names[parent])
            parent = by_id[parent].get("p")
        if parent == base:
            item["folders"] = folders[::-1] if selection != "file" else []
            selected.append(item)
    return selected, names.get(base, names[root])


def file_url(item):
    folder = item.get("folder")
    command = {"a": "g", "g": 1, "ssl": 2, "n" if folder else "p": item["handle"]}
    return _api(command, folder)["g"]


def decrypt(response, item):
    raw = _decode(item["key"])
    key, nonce = _key(raw), raw[16:24]
    stream = AES.new(key, AES.MODE_CTR, nonce=nonce)
    mac = bytes(16)
    block = AES.new(key, AES.MODE_ECB)
    # MEGA authenticates increasingly large chunks, capped at 1 MiB.
    remaining = item["size"]
    for index in count(1):
        if not remaining:
            break
        length = min(remaining, index * 131072, 1048576)
        data = response.raw.read(length)
        if len(data) != length:
            raise ValueError("Incomplete MEGA download.")
        plain = stream.decrypt(data)
        chunk = AES.new(key, AES.MODE_CBC, nonce * 2)
        tag = chunk.encrypt(plain + bytes(-length % 16))[-16:]
        mac = block.encrypt(strxor(mac, tag))
        remaining -= length
        yield plain
    if strxor(mac[:4], mac[4:8]) + strxor(mac[8:12], mac[12:]) != raw[24:]:
        raise ValueError("MEGA file integrity check failed.")

"""Shared filesystem path utilities."""

from __future__ import annotations

import re


def sanitize_filename(name: str) -> str:
    """Remove characters invalid in filenames/directory names on Windows."""
    invalid = '<>:"/\\|?*'
    cleaned = "".join(c for c in name if c >= " " and c not in invalid)
    # A path component holds 255 characters at most, some of them 4 bytes.
    cleaned = cleaned.strip()[:150].encode("utf-8")[:230].decode("utf-8", "ignore")
    cleaned = cleaned.rstrip(". ")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", cleaned.split(".")[0].strip()):
        cleaned = f"_{cleaned}"  # Windows device names, whatever follows them
    return cleaned or "untitled"

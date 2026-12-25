# Copyright (c) serrebidev and contributors
# This file is part of blindDL.
# SPDX-License-Identifier: MIT

"""Optional integration with an externally installed gamdl.

gamdl's current PlayReady dependency pins an older cryptography line than
blindDL intentionally ships. Running gamdl as its own executable keeps those
dependency graphs isolated while still letting blindDL use the current gamdl
Apple Music downloader when it is installed.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

MIN_VERSION = (3, 9, 1)
_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


def _candidate_paths():
    explicit = os.environ.get("BLINDDL_GAMDL", "").strip()
    if explicit:
        yield explicit

    found = shutil.which("gamdl")
    if found:
        yield found

    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            yield os.path.join(local, "gamdl-venv", "Scripts", "gamdl.exe")
        roaming = os.environ.get("APPDATA", "")
        if roaming:
            scripts = Path(roaming) / "Python"
            if scripts.is_dir():
                for child in sorted(scripts.glob("Python*/Scripts/gamdl.exe"), reverse=True):
                    yield str(child)
    else:
        yield str(Path.home() / ".local" / "bin" / "gamdl")
        yield str(Path.home() / ".local" / "pipx" / "venvs" / "gamdl" / "bin" / "gamdl")


def _version(executable):
    try:
        result = subprocess.run(
            [executable, "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:  # noqa: BLE001 - an unreadable or mocked executable
        return None
    match = _VERSION_RE.search((result.stdout or "") + "\n" + (result.stderr or ""))
    if not match:
        return None
    return tuple(int(part or 0) for part in match.groups())


def _find_gamdl_info():
    """Return (executable path, version) for a usable gamdl, or (None, None)."""
    seen = set()
    for candidate in _candidate_paths():
        path = os.path.abspath(os.path.expanduser(candidate))
        key = os.path.normcase(path)
        if key in seen or not os.path.isfile(path):
            continue
        seen.add(key)
        version = _version(path)
        if version and version >= MIN_VERSION:
            return path, version
    return None, None


def find_gamdl():
    """Return a current gamdl executable, or None when none is usable."""
    return _find_gamdl_info()[0]


def _is_gamdl5(version):
    return bool(version) and version[0] >= 5


def _gamdl_auth_path():
    """Find gamdl 5's saved Apple Account file (default or configured)."""
    config_path = os.environ.get("GAMDL_CONFIG", "").strip()
    config_file = (Path(os.path.expanduser(config_path)) if config_path
                   else Path.home() / ".gamdl" / "config.yml")
    try:
        text = config_file.read_text(encoding="utf-8", errors="replace")
        match = re.search(
            r"^\s*apple_auth_path:\s*['\"]?([^'\"\n#]+)", text,
            re.MULTILINE,
        )
        if match:
            auth_path = Path(os.path.expanduser(match.group(1).strip()))
            if not auth_path.is_absolute():
                auth_path = config_file.parent / auth_path
            return auth_path
    except OSError:
        pass
    return Path.home() / ".gamdl" / "apple-auth.json"


def _cookies_have_media_token(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                fields = line.strip().split("\t")
                if len(fields) >= 7 and fields[5].strip() == "media-user-token" \
                        and fields[6].strip():
                    return True
    except OSError:
        return False
    return False


def _snapshot_files(root):
    snapshot = {}
    for dirpath, _dirs, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            snapshot[path] = (stat.st_size, stat.st_mtime_ns)
    return snapshot


def _has_new_nonempty_file(root, before):
    for path, (size, _mtime) in _snapshot_files(root).items():
        if size > 0 and before.get(path) != (size, _mtime):
            return True
        if size > 0 and path not in before:
            return True
    return False


def available(config=None):
    """True when gamdl is installed and has the sign-in it needs."""
    path, version = _find_gamdl_info()
    if not path:
        return False
    cookies = str((config or {}).get("apple_music_cookies") or "").strip()
    if _is_gamdl5(version):
        if not _gamdl_auth_path().is_file():
            return False
        # A configured but missing cookies file is a setup error the native
        # path will report clearly, not a reason to use gamdl silently.
        if cookies and not os.path.isfile(cookies):
            return False
        return True
    return bool(cookies and os.path.isfile(cookies)
                and _cookies_have_media_token(cookies))


def download(url, out_dir, config=None, cancel_event=None):
    """Download an Apple Music URL through gamdl.

    The caller owns catalogue/search behaviour. This function only hands the
    URL to a current external gamdl process and keeps its dependency
    environment separate from blindDL's.
    """
    executable = find_gamdl()
    if not executable:
        raise RuntimeError(
            "gamdl 3.9.1 or 5.x is not installed. Install gamdl separately "
            "or set BLINDDL_GAMDL to its executable."
        )

    version = _version(executable)
    cookies = str((config or {}).get("apple_music_cookies") or "").strip()
    audio_format = str((config or {}).get("apple_music_format") or "m4a")
    temp_dir = None
    if _is_gamdl5(version):
        if not _gamdl_auth_path().is_file():
            raise RuntimeError(
                "gamdl 5 needs an Apple Account sign-in. Run `gamdl auth` "
                "in a terminal once, then try again."
            )
        temp_dir = tempfile.mkdtemp(prefix="blinddl-gamdl-tmp-")
        command = [
            executable,
            "rip",
            url,
            "--output-dir",
            os.path.abspath(out_dir),
            "--temp-path",
            temp_dir,
            "--no-database",
            "--no-lyrics-file",
            "--no-progress",
            "--no-overwrite",
        ]
        if audio_format == "alac":
            command += ["--song-codec", "alac"]
    else:
        if not cookies or not os.path.isfile(cookies):
            raise RuntimeError(
                "No Apple Music cookies file configured. Export your browser "
                "cookies while logged in at music.apple.com (Settings, "
                "Accounts, Apple Music)."
            )
        command = [
            executable,
            "-n",
            "--no-exceptions",
            "--log-level",
            "WARNING",
            "--cookies-path",
            cookies,
            "--output-path",
            os.path.abspath(out_dir),
            url,
        ]

    os.makedirs(out_dir, exist_ok=True)
    before = _snapshot_files(os.path.abspath(out_dir))
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    log_path = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix="blinddl-gamdl-", suffix=".log", delete=False
        ) as log_file:
            log_path = log_file.name
            process = subprocess.Popen(
                command,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )

        while process.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                raise RuntimeError("Download cancelled")
            time.sleep(0.1)

        if process.returncode:
            detail = ""
            if log_path:
                try:
                    detail = Path(log_path).read_text(
                        encoding="utf-8", errors="replace"
                    ).strip()
                except OSError:
                    pass
            tail = detail[-1200:] if detail else "gamdl exited without an error message."
            raise RuntimeError(f"gamdl could not download the Apple Music URL: {tail}")

        if not _has_new_nonempty_file(os.path.abspath(out_dir), before):
            raise RuntimeError(
                "gamdl reported success but did not produce a new "
                "non-empty file.")
        return os.path.abspath(out_dir)
    finally:
        if log_path:
            try:
                os.unlink(log_path)
            except OSError:
                pass
        if temp_dir:
            shutil.rmtree(temp_dir, ignore_errors=True)

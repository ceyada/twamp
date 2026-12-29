"""
GitHub Releases Auto-Updater for Total War: Arena Open Launcher (`launcher/updater.py`)

Checks `https://api.github.com/repos/ceyada/twamp/releases/latest`, verifies semver,
downloads `TWA_Launcher.exe` safely with size & PE header validation, and performs
a clean atomic self-swap + relaunch on Windows!
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any, Callable

APP_VERSION = "1.7.0"
DEFAULT_GITHUB_REPO = "ceyada/twamp"

_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)(?:\.(\d+))?")


def parse_semver(tag: str | None) -> tuple[int, int, int]:
    m = _SEMVER_RE.search(str(tag or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def is_newer_version(latest_tag: str | None, current_ver: str = APP_VERSION) -> bool:
    return parse_semver(latest_tag) > parse_semver(current_ver)


def check_github_release(repo: str = DEFAULT_GITHUB_REPO, timeout: float = 6.0) -> dict[str, Any]:
    clean_repo = (repo or DEFAULT_GITHUB_REPO).strip().strip("/")
    url = f"https://api.github.com/repos/{clean_repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"TWALauncher/{APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as he:
        return {"ok": False, "current_version": f"v{APP_VERSION}", "update_available": False, "error": f"GitHub HTTP {he.code}"}
    except Exception as ex:
        return {"ok": False, "current_version": f"v{APP_VERSION}", "update_available": False, "error": str(ex)}

    tag = str(data.get("tag_name") or "").strip()
    assets = data.get("assets") or []
    exe_url = ""
    exe_size = 0
    for a in assets:
        if isinstance(a, dict) and str(a.get("name") or "").lower() == "twa_launcher.exe":
            exe_url = str(a.get("browser_download_url") or "")
            exe_size = int(a.get("size") or 0)
            break

    return {
        "ok": True,
        "current_version": f"v{APP_VERSION}",
        "latest_tag": tag,
        "update_available": bool(tag and is_newer_version(tag, APP_VERSION)),
        "release_name": str(data.get("name") or tag),
        "release_url": str(data.get("html_url") or f"https://github.com/{clean_repo}/releases/latest"),
        "release_notes": str(data.get("body") or "")[:2500],
        "published_at": str(data.get("published_at") or ""),
        "exe_url": exe_url,
        "exe_size": exe_size,
        "error": "",
    }


def download_and_install_launcher_update(
    exe_url: str,
    expected_size: int = 0,
    progress_cb: Callable[[int, int], None] | None = None,
) -> str:
    """
    Downloads the new `TWA_Launcher.exe` next to the running binary, validates PE header (`MZ`)
    and size, and spawns a clean Windows swap+relaunch script when running frozen (`.exe`).
    Returns `"restarting"` (caller should exit immediately) or `"saved:<path>"` (when running from `.py` source).
    """
    if not exe_url:
        raise ValueError("Missing TWA_Launcher.exe download URL in GitHub Release.")

    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        target_exe = os.path.abspath(sys.executable)
        new_path = target_exe + ".new"
    else:
        app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        target_exe = os.path.join(app_root, "TWA_Launcher.exe")
        new_path = target_exe + ".new"

    req = urllib.request.Request(exe_url, headers={"User-Agent": f"TWALauncher/{APP_VERSION}"})
    written = 0
    with urllib.request.urlopen(req, timeout=120.0) as resp, open(new_path, "wb") as out:
        total = int(resp.headers.get("Content-Length") or expected_size or 0)
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            written += len(chunk)
            if progress_cb:
                progress_cb(written, total)

    # Validate PE executable header (`MZ`) and expected byte count
    with open(new_path, "rb") as chk:
        sig = chk.read(2)
    if sig != b"MZ" or written < 100_000:
        try:
            os.remove(new_path)
        except OSError:
            pass
        raise RuntimeError("Downloaded file is not a valid Windows executable.")
    if expected_size > 0 and written != expected_size:
        try:
            os.remove(new_path)
        except OSError:
            pass
        raise RuntimeError(f"Download size mismatch ({written} != {expected_size}).")

    if not frozen:
        os.replace(new_path, target_exe)
        return f"saved:{target_exe}"

    if sys.platform != "win32":
        os.replace(new_path, target_exe)
        return "restarting"

    # Spawn a tiny hidden cmd helper that waits for this process to exit, swaps `.new` -> `.exe`, and relaunches!
    pid = os.getpid()
    bat_path = target_exe + ".swap.bat"
    bat_body = (
        "@echo off\r\n"
        f":wait\r\n"
        f"tasklist /FI \"PID eq {pid}\" 2>NUL | find /I \"{pid}\" >NUL\r\n"
        f"if not errorlevel 1 (\r\n"
        f"  ping -n 2 127.0.0.1 >NUL\r\n"
        f"  goto wait\r\n"
        f")\r\n"
        f"move /Y \"{new_path}\" \"{target_exe}\" >NUL\r\n"
        f"start \"\" \"{target_exe}\"\r\n"
        f"del /F /Q \"%~f0\" >NUL 2>&1\r\n"
    )
    with open(bat_path, "w", encoding="utf-8") as bf:
        bf.write(bat_body)

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(["cmd.exe", "/c", bat_path], creationflags=creationflags, close_fds=True)
    return "restarting"

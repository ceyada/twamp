"""
GitHub Releases Auto-Updater for Total War: Arena Open Dedicated Server (`server/updater.py`)

Features:
  - Checks `https://api.github.com/repos/<repo>/releases/latest` (default: `ceyada/twamp`)
  - Safe semver comparison (`v1.7.0`, `v1.8.0-rc1`, etc.)
  - Supports BOTH:
      1. Git-based deployments (e.g. Linux VPS `/opt/twamp/twamp` or Windows git clone):
         `git fetch --tags origin` + `git reset --hard <target>` (preserves all untracked
         runtime files: `arena.db`, `server_config.json`, `shop_config.json`, `economy_config.json`,
         `mods/`, `s3_storage/`, `server.log`).
      2. Standalone tarball/zip deployments (no `.git` directory):
         downloads official GitHub release tarball and updates ONLY code & static data files
         inside `TWA_Dedicated_Server/server/`, NEVER overwriting configs, database, mods, or blobs!
  - Optional `wait_for_empty_battles` guard: defers automatic restart until all live battles finish.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from typing import Any

from server.config import BASE_DIR, SERVER_DIR, load_server_config

logger = logging.getLogger("twa.updater")

SERVER_VERSION = "1.7.1"
DEFAULT_GITHUB_REPO = "ceyada/twamp"

# Files/prefixes inside `TWA_Dedicated_Server/server/` that MUST NEVER be overwritten by tarball updates
PROTECTED_REL_PREFIXES = (
    "server_config.json",
    "shop_config.json",
    "economy_config.json",
    "server.log",
    "arena.db",
    "s3_storage/",
    "mods/",
    "data/arena.db",
    "data/s3_storage/",
    "data/.runtime_cache/",
    "data/.catalog_index.sqlite",
    "plugins/plugins_state.json",
)

_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)(?:\.(\d+))?")


def parse_semver(tag: str | None) -> tuple[int, int, int]:
    m = _SEMVER_RE.search(str(tag or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def is_newer_version(latest_tag: str | None, current_ver: str = SERVER_VERSION) -> bool:
    return parse_semver(latest_tag) > parse_semver(current_ver)


def _find_git_root() -> str | None:
    cur = os.path.abspath(BASE_DIR)
    for _ in range(3):
        if os.path.isdir(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def _is_protected_rel(rel_under_server: str) -> bool:
    norm = rel_under_server.replace("\\", "/").lstrip("/")
    for pref in PROTECTED_REL_PREFIXES:
        if pref.endswith("/"):
            if norm.startswith(pref):
                return True
        elif norm == pref or norm.startswith(pref + "-"):
            return True
    return False


class ServerUpdater:
    def __init__(self):
        self.last_check_at: int = 0
        self.last_error: str = ""
        self.latest_release: dict[str, Any] | None = None
        self.update_in_progress: bool = False
        self.last_apply_result: dict[str, Any] | None = None

    def get_config(self) -> dict[str, Any]:
        cfg = load_server_config()
        u = cfg.get("updates") or {}
        return {
            "repo": str(u.get("repo") or DEFAULT_GITHUB_REPO).strip() or DEFAULT_GITHUB_REPO,
            "auto_check_enabled": bool(u.get("auto_check_enabled", True)),
            "auto_install_enabled": bool(u.get("auto_install_enabled", False)),
            "check_interval_minutes": max(10, min(1440, int(u.get("check_interval_minutes", 60) or 60))),
            "wait_for_empty_battles": bool(u.get("wait_for_empty_battles", True)),
        }

    def get_status(self) -> dict[str, Any]:
        ucfg = self.get_config()
        rel = self.latest_release or {}
        latest_tag = str(rel.get("tag_name") or "")
        avail = bool(latest_tag and is_newer_version(latest_tag, SERVER_VERSION))
        git_root = _find_git_root()
        return {
            "current_version": f"v{SERVER_VERSION}",
            "repo": ucfg["repo"],
            "install_mode": "git" if git_root else "tarball",
            "git_root": git_root or "",
            "config": ucfg,
            "last_check_at": self.last_check_at,
            "last_error": self.last_error,
            "update_available": avail,
            "update_in_progress": self.update_in_progress,
            "latest": {
                "tag": latest_tag,
                "name": str(rel.get("name") or latest_tag),
                "url": str(rel.get("html_url") or ""),
                "published_at": str(rel.get("published_at") or ""),
                "body": str(rel.get("body") or "")[:3000],
                "tarball_url": str(rel.get("tarball_url") or ""),
            } if rel else None,
            "last_apply_result": self.last_apply_result,
        }

    def check_latest_sync(self, timeout: float = 8.0) -> dict[str, Any]:
        ucfg = self.get_config()
        repo = ucfg["repo"]
        url = f"https://api.github.com/repos/{repo}/releases/latest"
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"TWAMP-Server/{SERVER_VERSION}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if isinstance(data, dict) and data.get("tag_name"):
                self.latest_release = data
                self.last_check_at = int(time.time())
                self.last_error = ""
            else:
                self.last_error = "Invalid GitHub release response"
        except urllib.error.HTTPError as he:
            self.last_check_at = int(time.time())
            self.last_error = f"GitHub HTTP {he.code}"
        except Exception as ex:
            self.last_check_at = int(time.time())
            self.last_error = str(ex)
        return self.get_status()

    def apply_update_sync(self, target_tag: str | None = None, force: bool = False) -> dict[str, Any]:
        if self.update_in_progress:
            return {"ok": False, "message": "Update already in progress"}
        self.update_in_progress = True
        try:
            if not self.latest_release:
                self.check_latest_sync()
            rel = self.latest_release or {}
            tag = str(target_tag or rel.get("tag_name") or "").strip()
            if not tag:
                return {"ok": False, "message": self.last_error or "Could not determine latest GitHub release tag."}
            if not force and not is_newer_version(tag, SERVER_VERSION):
                return {"ok": True, "updated": False, "restart_required": False, "message": f"Already up to date (v{SERVER_VERSION}).", "tag": tag}

            git_root = _find_git_root()
            if git_root and shutil.which("git"):
                res = self._apply_via_git(git_root, tag)
            else:
                tar_url = str(rel.get("tarball_url") or f"https://api.github.com/repos/{self.get_config()['repo']}/tarball/{tag}")
                res = self._apply_via_tarball(tar_url, tag)
            self.last_apply_result = res
            return res
        except Exception as ex:
            res = {"ok": False, "updated": False, "restart_required": False, "message": str(ex)}
            self.last_apply_result = res
            return res
        finally:
            self.update_in_progress = False

    def _apply_via_git(self, git_root: str, tag: str) -> dict[str, Any]:
        def _git(*args: str) -> str:
            p = subprocess.run(
                ["git", "-C", git_root, *args],
                capture_output=True,
                text=True,
                timeout=90,
            )
            if p.returncode != 0:
                raise RuntimeError(f"git {' '.join(args)} failed: {(p.stderr or p.stdout).strip()}")
            return (p.stdout or "").strip()

        old_req = ""
        req_path = os.path.join(BASE_DIR, "requirements.txt")
        if os.path.isfile(req_path):
            old_req = open(req_path, "r", encoding="utf-8", errors="ignore").read()

        _git("fetch", "--tags", "origin")
        # Checkout release tag commit on main (fast-forward/reset preserving all gitignored DB & configs!)
        try:
            _git("reset", "--hard", tag)
        except Exception:
            _git("reset", "--hard", "origin/main")

        new_head = _git("log", "-1", "--oneline")

        # Update pip dependencies only if requirements.txt actually changed
        if os.path.isfile(req_path):
            new_req = open(req_path, "r", encoding="utf-8", errors="ignore").read()
            if new_req != old_req:
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-q", "-r", req_path],
                    timeout=180,
                )

        logger.info(f"[UPDATER] Git update to {tag} succeeded: {new_head}")
        return {
            "ok": True,
            "updated": True,
            "restart_required": True,
            "method": "git",
            "tag": tag,
            "head": new_head,
            "message": f"Updated via git to {tag} ({new_head}). Restarting server...",
        }

    def _apply_via_tarball(self, tarball_url: str, tag: str) -> dict[str, Any]:
        req = urllib.request.Request(
            tarball_url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"TWAMP-Server/{SERVER_VERSION}",
            },
        )
        with urllib.request.urlopen(req, timeout=60.0) as resp:
            raw = resp.read()

        updated_files = 0
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                parts = member.name.split("/", 1)
                if len(parts) < 2:
                    continue
                rel = parts[1].replace("\\", "/")
                if not rel.startswith("TWA_Dedicated_Server/server/"):
                    continue
                sub = rel[len("TWA_Dedicated_Server/server/") :]
                if not sub or ".." in sub or _is_protected_rel(sub):
                    continue
                fobj = tf.extractfile(member)
                if fobj is None:
                    continue
                dst = os.path.join(SERVER_DIR, sub.replace("/", os.sep))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                tmp = f"{dst}.upd.tmp"
                with open(tmp, "wb") as out:
                    out.write(fobj.read())
                os.replace(tmp, dst)
                updated_files += 1

        if updated_files == 0:
            raise RuntimeError("Tarball did not contain any server files to update.")
        logger.info(f"[UPDATER] Tarball update to {tag} updated {updated_files} files.")
        return {
            "ok": True,
            "updated": True,
            "restart_required": True,
            "method": "tarball",
            "tag": tag,
            "files_updated": updated_files,
            "message": f"Updated {updated_files} server files from {tag}. Restarting server...",
        }


def trigger_clean_restart(delay_sec: float = 1.2) -> None:
    """
    Triggers a clean process restart after sending the HTTP response:
      - Under systemd (`INVOCATION_ID` set on Linux), exiting cleanly lets systemd (`Restart=always`)
        bring the updated process right back up in ~1s.
      - Otherwise (Windows / manual Linux launch), spawns a fresh server process via `os.execv` / `Popen`.
    """
    import threading

    def _do_restart():
        time.sleep(delay_sec)
        if os.environ.get("INVOCATION_ID") or os.environ.get("JOURNAL_STREAM"):
            logger.info("[UPDATER] Exiting so systemd restarts twamp.service onto updated version...")
            os._exit(0)
        try:
            os.execv(sys.executable, [sys.executable] + sys.argv)
        except Exception:
            try:
                subprocess.Popen([sys.executable] + sys.argv, cwd=BASE_DIR)
            except Exception:
                pass
            os._exit(0)

    threading.Thread(target=_do_restart, daemon=True).start()


server_updater = ServerUpdater()

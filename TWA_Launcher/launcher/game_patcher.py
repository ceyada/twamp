"""
Smart Total War: Arena Game Auto-Finder & Safe SHA-256 Client Patcher
(`launcher/game_patcher.py`)

Features:
  1. Multi-source Game Auto-Discovery:
     - Saved user config, launcher current/parent directories
     - Steam Registry + `libraryfolders.vdf` parsing
     - Windows Uninstall Registry keys
     - Common folders & fast 2-level scan across ALL logical drives (C:..Z:)
  2. Verified SHA-256 Client Patching:
     - Reads `client_patch/game_dll_patch.json` (27 exact binary hunks — 314 bytes total!)
     - Backs up vanilla `game.dll` -> `game.dll.orig.bak`, `npl-base.dll` -> `.orig.bak`, `npl-sdk.dll` -> `.orig.bak`
     - Patches `game.dll` and verifies exact resulting SHA-256
     - Installs `npl-base.dll`, `npl-sdk.dll`, `twa_mod.dll`, `twa_mod.lua`, `stack_config.json`
     - Full 1-click Restore Vanilla Backup support
  3. Windows Desktop & Start Menu `.lnk` Shortcut Creator (zero third-party dependencies)
"""

import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from typing import Any, Callable

from launcher.paths import get_app_dir, get_icon_path, get_patch_dir, load_launcher_config

COMPANION_FILES = ("online_platform_netease.Release.dll", "twa_mod.dll", "twa_mod.lua")
LEGACY_NETEASE_DLLS = ("npl-base.dll", "npl-sdk.dll")
FOREIGN_REVERTS_FILE = "foreign_game_dll_reverts.json"
FOREIGN_BACKUP_DIR = "_other_launcher_backup"
FOREIGN_MOD_PACKS = ("ad_arma.pack",)
# Confirmed absent in vanilla Total War: Arena build 35732 root folder:
FOREIGN_PROXY_DLLS = (
    "version.dll",
    "winmm.dll",
    "dinput8.dll",
    "dxgi.dll",
    "ws2_32.dll",
    "winhttp.dll",
    "dsound.dll",
    "dbghelp.dll",
)
VANILLA_GAME_DLL_SIZE = 24180472
BUILTIN_RU_PACK = "twa_loc_ru.pack"
CUSTOM_RU_PACK = "local_ru_custom.pack"
BUILTIN_ES_PACK = "twa_loc_es.pack"
CUSTOM_ES_PACK = "local_es_custom.pack"


def inspect_game_localization(game_dir: str) -> dict[str, Any]:
    """Detects available Russian and Spanish localization packs in `<game_dir>/data/` and bundled `client_patch/`."""
    data_dir = os.path.join(game_dir, "data") if game_dir else ""
    custom_path = os.path.join(data_dir, CUSTOM_RU_PACK) if data_dir else ""
    builtin_dst = os.path.join(data_dir, BUILTIN_RU_PACK) if data_dir else ""
    builtin_src = os.path.join(get_patch_dir(), BUILTIN_RU_PACK)
    # Also detect if user manually placed an external `local_ru.pack` in data/
    legacy_ru = os.path.join(data_dir, "local_ru.pack") if data_dir else ""

    has_custom = bool(custom_path and os.path.isfile(custom_path))
    has_legacy = bool(legacy_ru and os.path.isfile(legacy_ru))
    has_builtin_installed = bool(builtin_dst and os.path.isfile(builtin_dst))
    has_builtin_bundled = os.path.isfile(builtin_src)

    active_pack = ""
    source = "none"
    if has_custom:
        active_pack = CUSTOM_RU_PACK
        source = "custom"
    elif has_legacy:
        active_pack = "local_ru.pack"
        source = "custom"
    elif has_builtin_installed:
        active_pack = BUILTIN_RU_PACK
        source = "builtin"

    # Spanish localization detection
    es_custom_path = os.path.join(data_dir, CUSTOM_ES_PACK) if data_dir else ""
    es_legacy = os.path.join(data_dir, "local_es.pack") if data_dir else ""
    es_builtin_dst = os.path.join(data_dir, BUILTIN_ES_PACK) if data_dir else ""
    es_builtin_src = os.path.join(get_patch_dir(), BUILTIN_ES_PACK)

    has_es_custom = bool(es_custom_path and os.path.isfile(es_custom_path))
    has_es_legacy = bool(es_legacy and os.path.isfile(es_legacy))
    has_es_builtin_installed = bool(es_builtin_dst and os.path.isfile(es_builtin_dst))
    has_es_builtin_bundled = os.path.isfile(es_builtin_src)

    active_es_pack = ""
    es_source = "none"
    if has_es_custom:
        active_es_pack = CUSTOM_ES_PACK
        es_source = "custom"
    elif has_es_legacy:
        active_es_pack = "local_es.pack"
        es_source = "custom"
    elif has_es_builtin_installed:
        active_es_pack = BUILTIN_ES_PACK
        es_source = "builtin"

    return {
        "has_custom": has_custom or has_legacy,
        "has_builtin_installed": has_builtin_installed,
        "has_builtin_bundled": has_builtin_bundled,
        "active_ru_pack": active_pack,
        "source": source,
        "has_es_custom": has_es_custom or has_es_legacy,
        "has_es_builtin_installed": has_es_builtin_installed,
        "has_es_builtin_bundled": has_es_builtin_bundled,
        "active_es_pack": active_es_pack,
        "es_source": es_source,
    }


def ensure_ru_loc_pack_installed(game_dir: str) -> str | None:
    """
    Ensures the built-in Russian localization pack (`twa_loc_ru.pack`) is copied/updated
    into `<game_dir>/data/`. Returns the pack basename to mount in `User.script.txt`, or None.
    Custom user-imported `local_ru_custom.pack` (or `local_ru.pack`) takes priority.
    """
    if not is_valid_game_dir(game_dir):
        return None
    data_dir = os.path.join(game_dir, "data")
    for custom_name in (CUSTOM_RU_PACK, "local_ru.pack"):
        if os.path.isfile(os.path.join(data_dir, custom_name)):
            return custom_name

    src = os.path.join(get_patch_dir(), BUILTIN_RU_PACK)
    dst = os.path.join(data_dir, BUILTIN_RU_PACK)
    if os.path.isfile(src):
        needs_copy = not os.path.isfile(dst) or sha256_file(src) != sha256_file(dst)
        if needs_copy:
            shutil.copy2(src, dst)
        return BUILTIN_RU_PACK
    return BUILTIN_RU_PACK if os.path.isfile(dst) else None


def ensure_es_loc_pack_installed(game_dir: str) -> str | None:
    """
    Ensures the built-in Spanish localization pack (`twa_loc_es.pack`) is copied/updated
    into `<game_dir>/data/`. Returns the pack basename to mount in `User.script.txt`, or None.
    """
    if not is_valid_game_dir(game_dir):
        return None
    data_dir = os.path.join(game_dir, "data")
    for custom_name in (CUSTOM_ES_PACK, "local_es.pack"):
        if os.path.isfile(os.path.join(data_dir, custom_name)):
            return custom_name

    src = os.path.join(get_patch_dir(), BUILTIN_ES_PACK)
    dst = os.path.join(data_dir, BUILTIN_ES_PACK)
    if os.path.isfile(src):
        needs_copy = not os.path.isfile(dst) or sha256_file(src) != sha256_file(dst)
        if needs_copy:
            shutil.copy2(src, dst)
        return BUILTIN_ES_PACK
    return BUILTIN_ES_PACK if os.path.isfile(dst) else None


def ensure_game_loc_pack_installed(game_dir: str, game_language: str) -> str | None:
    """Installs and returns the active localization `.pack` for `'ru'` or `'es'`, or `None` for `'en'`."""
    code = str(game_language or "en").strip().lower()
    if code == "ru":
        return ensure_ru_loc_pack_installed(game_dir)
    if code == "es":
        return ensure_es_loc_pack_installed(game_dir)
    return None


def install_external_ru_pack(game_dir: str, src_pack_path: str) -> str:
    """Validates and copies a user-supplied Russian `.pack` (PFH4/PFH5) into `<game_dir>/data/local_ru_custom.pack`."""
    if not is_valid_game_dir(game_dir):
        raise ValueError("Invalid Total War: Arena game directory.")
    if not os.path.isfile(src_pack_path):
        raise FileNotFoundError(src_pack_path)
    with open(src_pack_path, "rb") as f:
        hdr = f.read(4)
    if hdr not in (b"PFH4", b"PFH5"):
        raise ValueError("Selected file is not a valid Total War PFH4/PFH5 .pack archive.")
    dst = os.path.join(game_dir, "data", CUSTOM_RU_PACK)
    shutil.copy2(src_pack_path, dst)
    return CUSTOM_RU_PACK


def remove_external_ru_pack(game_dir: str) -> bool:
    if not is_valid_game_dir(game_dir):
        return False
    removed = False
    for name in (CUSTOM_RU_PACK,):
        p = os.path.join(game_dir, "data", name)
        if os.path.isfile(p):
            os.remove(p)
            removed = True
    return removed


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def load_patch_manifest() -> dict[str, Any]:
    path = os.path.join(get_patch_dir(), "game_dll_patch.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_foreign_reverts() -> dict[str, Any] | None:
    path = os.path.join(get_patch_dir(), FOREIGN_REVERTS_FILE)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def find_vanilla_game_dll_backup(game_dir: str, vanilla_sha: str) -> str | None:
    """
    Scans `game_dir` (and `_other_launcher_backup/`) for any `game.dll.*` backup file
    matching the exact vanilla build 35732 size and SHA-256.
    """
    target_sha = vanilla_sha.lower()
    preferred = ("game.dll.orig.bak", "game.dll.bak", "game.dll.orig", "game.dll.revival")
    candidates: list[str] = []
    seen: set[str] = set()

    def _add(p: str):
        norm = os.path.normcase(os.path.abspath(p))
        if norm not in seen and os.path.isfile(p):
            seen.add(norm)
            candidates.append(p)

    for name in preferred:
        _add(os.path.join(game_dir, name))

    for scan_dir in (game_dir, os.path.join(game_dir, FOREIGN_BACKUP_DIR)):
        if not os.path.isdir(scan_dir):
            continue
        try:
            for entry in os.scandir(scan_dir):
                if not entry.is_file(follow_symlinks=False):
                    continue
                low = entry.name.lower()
                if low.startswith("game.dll.") and low != "game.dll":
                    _add(entry.path)
        except OSError:
            pass

    for path in candidates:
        try:
            if os.path.getsize(path) != VANILLA_GAME_DLL_SIZE:
                continue
            if sha256_file(path) == target_sha:
                return path
        except OSError:
            continue
    return None


def try_revert_foreign_game_dll(buf: bytes | bytearray, vanilla_sha: str) -> tuple[bytes, str] | None:
    """
    Attempts to revert a third-party patched `game.dll` in RAM back to exact vanilla
    build 35732 using the compact open-source revert manifest (`foreign_game_dll_reverts.json`).
    Succeeds ONLY when the resulting bytes cryptographically match `vanilla_sha` (SHA-256).
    """
    if len(buf) != VANILLA_GAME_DLL_SIZE:
        return None
    reverts = load_foreign_reverts()
    if not reverts:
        return None
    target_sha = vanilla_sha.lower()
    for prof in reverts.get("profiles") or []:
        cand = bytearray(buf)
        ok = True
        for e in prof.get("entries") or []:
            off = int(e["offset"])
            if "orig" in e:
                raw = bytes.fromhex(e["orig"])
                end = off + len(raw)
                if off < 0 or end > len(cand):
                    ok = False
                    break
                cand[off:end] = raw
            elif "fill" in e and "len" in e:
                fill_b = bytes.fromhex(e["fill"])
                ln = int(e["len"])
                end = off + ln
                if len(fill_b) != 1 or ln <= 0 or off < 0 or end > len(cand):
                    ok = False
                    break
                cand[off:end] = fill_b * ln
        if not ok:
            continue
        if hashlib.sha256(cand).hexdigest().lower() == target_sha:
            return bytes(cand), str(prof.get("name") or prof.get("id") or "foreign")
    return None


def detect_foreign_launcher_tails(game_dir: str) -> list[str]:
    """
    Detects leftover files from other Total War: Arena launchers (`ad-arma` etc.)
    that could conflict with our clean client (`data/ad_arma.pack`, `data/wad.pack.revival`,
    `data/*.pack.orig`, or third-party proxy DLLs in the game root).
    """
    tails: list[str] = []
    if not game_dir or not os.path.isdir(game_dir):
        return tails
    data_dir = os.path.join(game_dir, "data")
    if os.path.isdir(data_dir):
        if os.path.isfile(os.path.join(data_dir, "wad.pack.revival")):
            tails.append("data/wad.pack.revival")
        for mp in FOREIGN_MOD_PACKS:
            if os.path.isfile(os.path.join(data_dir, mp)):
                tails.append(f"data/{mp}")
        try:
            for entry in sorted(os.scandir(data_dir), key=lambda e: e.name.lower()):
                if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".pack.orig"):
                    tails.append(f"data/{entry.name}")
        except OSError:
            pass
    proxy_set = {d.lower() for d in FOREIGN_PROXY_DLLS}
    try:
        for entry in sorted(os.scandir(game_dir), key=lambda e: e.name.lower()):
            if entry.is_file(follow_symlinks=False) and entry.name.lower() in proxy_set:
                tails.append(entry.name)
    except OSError:
        pass
    return tails


def _backup_file_copy(game_dir: str, src_path: str, rel_dst: str) -> str:
    """Copies `src_path` into `<game_dir>/_other_launcher_backup/<rel_dst>` without deleting `src_path`."""
    dst = os.path.join(game_dir, FOREIGN_BACKUP_DIR, rel_dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        base, ext = os.path.splitext(dst)
        idx = 1
        while os.path.exists(f"{base}.{idx}{ext}"):
            idx += 1
        dst = f"{base}.{idx}{ext}"
    shutil.copy2(src_path, dst)
    return dst


def _quarantine_file(game_dir: str, src_path: str, rel_dst: str) -> str:
    """Moves `src_path` into `<game_dir>/_other_launcher_backup/<rel_dst>` without overwriting prior backups."""
    dst = os.path.join(game_dir, FOREIGN_BACKUP_DIR, rel_dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        base, ext = os.path.splitext(dst)
        idx = 1
        while os.path.exists(f"{base}.{idx}{ext}"):
            idx += 1
        dst = f"{base}.{idx}{ext}"
    shutil.move(src_path, dst)
    return dst


def cleanup_foreign_launcher_files(
    game_dir: str, progress_cb: Callable[[str], None] | None = None
) -> list[str]:
    """
    Safely cleans up leftover files from third-party launchers (e.g. `ad-arma`):
      - Restores vanilla `data/wad.pack` from `data/wad.pack.revival`
      - Restores vanilla `data/<name>.pack` from any `data/<name>.pack.orig`
      - Moves foreign packs (`data/ad_arma.pack`) and proxy DLLs into `_other_launcher_backup/`
    """
    def _log(msg: str):
        if progress_cb:
            progress_cb(msg)

    actions: list[str] = []
    data_dir = os.path.join(game_dir, "data")
    if os.path.isdir(data_dir):
        # 1. Restore data/wad.pack from data/wad.pack.revival
        wad_rev = os.path.join(data_dir, "wad.pack.revival")
        wad_cur = os.path.join(data_dir, "wad.pack")
        if os.path.isfile(wad_rev):
            if os.path.isfile(wad_cur):
                _quarantine_file(game_dir, wad_cur, os.path.join("data", "wad.pack.foreign"))
            os.replace(wad_rev, wad_cur)
            _log("  -> Восстановлен оригинальный data/wad.pack из wad.pack.revival")
            actions.append("restored:data/wad.pack")

        # 2. Restore any data/<name>.pack from data/<name>.pack.orig
        try:
            orig_entries = [
                e for e in os.scandir(data_dir)
                if e.is_file(follow_symlinks=False) and e.name.lower().endswith(".pack.orig")
            ]
        except OSError:
            orig_entries = []
        for entry in sorted(orig_entries, key=lambda e: e.name.lower()):
            orig_pack_name = entry.name[:-5]  # strip ".orig"
            cur_pack = os.path.join(data_dir, orig_pack_name)
            if os.path.isfile(cur_pack):
                _quarantine_file(game_dir, cur_pack, os.path.join("data", f"{orig_pack_name}.foreign"))
            os.replace(entry.path, cur_pack)
            _log(f"  -> Восстановлен оригинальный data/{orig_pack_name} из {entry.name}")
            actions.append(f"restored:data/{orig_pack_name}")

        # 3. Quarantine foreign .pack mods (e.g. data/ad_arma.pack)
        for mp in FOREIGN_MOD_PACKS:
            mp_path = os.path.join(data_dir, mp)
            if os.path.isfile(mp_path):
                _quarantine_file(game_dir, mp_path, os.path.join("data", mp))
                _log(f"  -> Перемещён чужой пакет data/{mp} в {FOREIGN_BACKUP_DIR}/")
                actions.append(f"quarantined:data/{mp}")

    # 4. Quarantine foreign proxy DLLs in root game dir (never touches vanilla DLLs)
    proxy_set = {d.lower() for d in FOREIGN_PROXY_DLLS}
    try:
        root_entries = [
            e for e in os.scandir(game_dir)
            if e.is_file(follow_symlinks=False) and e.name.lower() in proxy_set
        ]
    except OSError:
        root_entries = []
    for entry in sorted(root_entries, key=lambda e: e.name.lower()):
        _quarantine_file(game_dir, entry.path, entry.name)
        _log(f"  -> Перемещена сторонняя прокси-DLL {entry.name} в {FOREIGN_BACKUP_DIR}/")
        actions.append(f"quarantined:{entry.name}")

    return actions


def is_valid_game_dir(path: str) -> bool:
    if not path or not os.path.isdir(path):
        return False
    return (
        os.path.isfile(os.path.join(path, "Arena.exe"))
        and os.path.isfile(os.path.join(path, "game.dll"))
        and os.path.isdir(os.path.join(path, "data"))
    )


def _get_windows_drives() -> list[str]:
    if sys.platform != "win32":
        return []
    drives = []
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                letter = chr(ord("A") + i)
                root = f"{letter}:\\"
                # Skip floppy / CD-ROM (DRIVE_FIXED = 3, DRIVE_REMOVABLE = 2, DRIVE_REMOTE = 4)
                dtype = ctypes.windll.kernel32.GetDriveTypeW(root)
                if dtype in (2, 3, 4):
                    drives.append(root)
    except Exception:
        for ch in "CDEFGH":
            if os.path.isdir(f"{ch}:\\"):
                drives.append(f"{ch}:\\")
    return drives


def _discover_steam_libraries() -> list[str]:
    libs: list[str] = []
    if sys.platform != "win32":
        return libs
    try:
        import winreg

        for root_key in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for sub in (r"Software\Valve\Steam", r"Software\WOW6432Node\Valve\Steam"):
                try:
                    with winreg.OpenKey(root_key, sub) as k:
                        sp, _ = winreg.QueryValueEx(k, "SteamPath")
                        if sp and os.path.isdir(sp):
                            libs.append(os.path.normpath(sp))
                except OSError:
                    pass
    except Exception:
        pass

    extra: list[str] = []
    for sp in list(libs):
        vdf = os.path.join(sp, "steamapps", "libraryfolders.vdf")
        if os.path.isfile(vdf):
            try:
                txt = open(vdf, "r", encoding="utf-8", errors="ignore").read()
                for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
                    p = os.path.normpath(m.group(1).replace("\\\\", "\\"))
                    if os.path.isdir(p):
                        extra.append(p)
            except Exception:
                pass
    return list(dict.fromkeys(libs + extra))


def _discover_registry_install_dirs() -> list[str]:
    dirs: list[str] = []
    if sys.platform != "win32":
        return dirs
    try:
        import winreg

        roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        for hk, path in roots:
            try:
                with winreg.OpenKey(hk, path) as base:
                    i = 0
                    while True:
                        try:
                            subname = winreg.EnumKey(base, i)
                            i += 1
                        except OSError:
                            break
                        try:
                            with winreg.OpenKey(base, subname) as sk:
                                dname = ""
                                loc = ""
                                try:
                                    dname = str(winreg.QueryValueEx(sk, "DisplayName")[0])
                                except OSError:
                                    pass
                                try:
                                    loc = str(winreg.QueryValueEx(sk, "InstallLocation")[0])
                                except OSError:
                                    pass
                                if loc and ("arena" in dname.lower() or "arena" in loc.lower()):
                                    dirs.append(os.path.normpath(loc))
                        except OSError:
                            continue
            except OSError:
                continue
    except Exception:
        pass
    return dirs


def find_game_installations(progress_cb: Callable[[str], None] | None = None) -> list[str]:
    """
    Scans saved config, local/parent dirs, Steam libraries, Registry, and all logical drives
    to discover every valid `Total War: Arena` installation cleanly and fast.
    """
    candidates: list[str] = []
    found: list[str] = []
    seen: set[str] = set()

    def _try(p: str):
        if not p:
            return
        norm = os.path.normcase(os.path.abspath(p))
        if norm in seen:
            return
        seen.add(norm)
        if is_valid_game_dir(p):
            found.append(os.path.abspath(p))

    # 1. Saved config + current & parent dirs of launcher/installer
    cfg_dir = load_launcher_config().get("game_dir", "")
    app_dir = get_app_dir()
    candidates.extend([
        cfg_dir,
        app_dir,
        os.path.dirname(app_dir),
        os.path.dirname(os.path.dirname(app_dir)),
        os.getcwd(),
    ])
    for c in candidates:
        _try(c)

    # 2. Steam libraries & Uninstall Registry
    if progress_cb:
        progress_cb("Проверка Steam и реестра Windows...")
    for slib in _discover_steam_libraries():
        for name in ("Total War ARENA", "Total War Arena", "TotalWar_Arena", "Arena"):
            _try(os.path.join(slib, "steamapps", "common", name))
    for rdir in _discover_registry_install_dirs():
        _try(rdir)

    # 3. Common paths + smart 2-level scan on all fixed drives
    common_rel = [
        "TotalWar_Arena",
        "Total War Arena",
        "Total War ARENA",
        r"Games\TotalWar_Arena",
        r"Games\Total War Arena",
        r"Games\Total War ARENA",
        r"Games\Arena",
        r"Program Files\Total War Arena",
        r"Program Files (x86)\Total War Arena",
        r"Program Files\TotalWar_Arena",
        r"Program Files (x86)\TotalWar_Arena",
        r"Program Files (x86)\Wargaming\Total War ARENA",
        r"NetEase\Total War Arena",
        r"NetEase\TotalWar_Arena",
    ]
    drives = _get_windows_drives()
    for drv in drives:
        if progress_cb:
            progress_cb(f"Сканирование диска {drv} ...")
        for rel in common_rel:
            _try(os.path.join(drv, rel))
        # Fast 2-level scan of root folders containing "arena" or "games" / "total"
        try:
            for entry in os.scandir(drv):
                if not entry.is_dir(follow_symlinks=False):
                    continue
                low = entry.name.lower()
                if "arena" in low or "total" in low:
                    _try(entry.path)
                if any(k in low for k in ("game", "игр", "total", "arena", "steam", "netease", "wargaming")):
                    try:
                        for sub in os.scandir(entry.path):
                            if sub.is_dir(follow_symlinks=False) and (
                                "arena" in sub.name.lower() or "total" in sub.name.lower()
                            ):
                                _try(sub.path)
                    except OSError:
                        pass
        except OSError:
            pass

    return found


def inspect_client_patch_status(game_dir: str) -> dict[str, Any]:
    """
    Returns detailed per-file patch status for `game_dir`:
      - `valid`: bool
      - `ready`: bool (True when game.dll + companion files + stack_config are ready & no foreign tails remain)
      - `game_dll`: 'patched' | 'vanilla' | 'foreign_migratable' | 'custom' | 'missing'
      - `migration_source`: str (e.g. 'backup:game.dll.bak' or 'revert:Ad-Arma Launcher (build 35732)' or '')
      - `foreign_tails`: list[str]
      - `companions`: {filename: 'installed' | 'needs_install'}
      - `stack_config`: bool
      - `has_backup`: bool
    """
    if not is_valid_game_dir(game_dir):
        return {
            "valid": False,
            "ready": False,
            "game_dll": "missing",
            "migration_source": "",
            "foreign_tails": [],
            "companions": {fn: "needs_install" for fn in COMPANION_FILES},
            "stack_config": False,
            "has_backup": False,
        }

    manifest = load_patch_manifest()
    patch_dir = get_patch_dir()

    gdll = os.path.join(game_dir, "game.dll")
    g_sha = sha256_file(gdll)
    vanilla_sha = manifest["vanilla_sha256"].lower()
    prev_shas = [str(x).lower() for x in (manifest.get("previous_patched_sha256") or [])]
    migration_source = ""
    if g_sha == manifest["patched_sha256"].lower():
        g_state = "patched"
    elif g_sha == vanilla_sha or g_sha in prev_shas:
        g_state = "vanilla"
    else:
        bak = find_vanilla_game_dll_backup(game_dir, vanilla_sha)
        if bak:
            g_state = "foreign_migratable"
            migration_source = f"backup:{os.path.basename(bak)}"
        else:
            rev = None
            try:
                if os.path.getsize(gdll) == VANILLA_GAME_DLL_SIZE:
                    with open(gdll, "rb") as f:
                        rev = try_revert_foreign_game_dll(f.read(), vanilla_sha)
            except OSError:
                rev = None
            if rev is not None:
                g_state = "foreign_migratable"
                migration_source = f"revert:{rev[1]}"
            else:
                g_state = "custom"

    comps: dict[str, str] = {}
    for fn in COMPANION_FILES:
        dst = os.path.join(game_dir, fn)
        src = os.path.join(patch_dir, fn)
        if os.path.isfile(dst) and os.path.isfile(src) and sha256_file(dst) == sha256_file(src):
            comps[fn] = "installed"
        else:
            comps[fn] = "needs_install"

    has_stack = os.path.isfile(os.path.join(game_dir, "stack_config.json"))
    has_bak = (
        os.path.isfile(os.path.join(game_dir, "game.dll.orig.bak"))
        or os.path.isfile(os.path.join(game_dir, "game.dll.bak"))
        or find_vanilla_game_dll_backup(game_dir, vanilla_sha) is not None
    )
    foreign_tails = detect_foreign_launcher_tails(game_dir)

    ready = (
        g_state == "patched"
        and all(v == "installed" for v in comps.values())
        and has_stack
        and not foreign_tails
    )
    return {
        "valid": True,
        "ready": ready,
        "game_dll": g_state,
        "migration_source": migration_source,
        "foreign_tails": foreign_tails,
        "companions": comps,
        "stack_config": has_stack,
        "has_backup": has_bak,
    }


def _apply_hunks_and_write_game_dll(
    gdll_path: str,
    src_bytes: bytes | bytearray,
    manifest: dict[str, Any],
    is_upgrade: bool = False,
) -> None:
    buf = bytearray(src_bytes)
    for h in manifest["hunks"]:
        off = int(h["offset"])
        orig_b = bytes.fromhex(h["orig"])
        pat_b = bytes.fromhex(h["patch"])
        cur_b = bytes(buf[off : off + len(orig_b)])
        if cur_b != orig_b and not (is_upgrade and cur_b == pat_b):
            raise RuntimeError(f"Несовпадение байтов game.dll по смещению 0x{off:x}!")
        buf[off : off + len(pat_b)] = pat_b
    new_sha = hashlib.sha256(buf).hexdigest().lower()
    if new_sha != manifest["patched_sha256"].lower():
        raise RuntimeError("Контрольная сумма после патча game.dll не совпала!")
    tmp_path = gdll_path + ".patched.tmp"
    with open(tmp_path, "wb") as f:
        f.write(buf)
    os.replace(tmp_path, gdll_path)


def apply_client_patch(
    game_dir: str,
    server_ip: str = "127.0.0.1",
    server_port: int = 8000,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """
    Safely patches a vanilla `Total War: Arena` build 35732 installation (idempotent!),
    and automatically migrates installations previously patched by third-party launchers
    (such as `ad-arma`) by reverting `game.dll` to verified vanilla SHA-256 and cleaning
    up foreign `.pack` / proxy DLL leftovers.
    """
    def _log(msg: str):
        if progress_cb:
            progress_cb(msg)

    if not is_valid_game_dir(game_dir):
        raise ValueError(f"В папке '{game_dir}' не найдены Arena.exe, game.dll и data/.")

    manifest = load_patch_manifest()
    patch_dir = get_patch_dir()
    gdll_path = os.path.join(game_dir, "game.dll")
    g_sha = sha256_file(gdll_path)
    vanilla_sha = manifest["vanilla_sha256"].lower()
    bak_path = os.path.join(game_dir, "game.dll.orig.bak")

    # 1. Patch game.dll (or verify already patched / upgrade / auto-migrate foreign launcher patch)
    prev_shas = [str(x).lower() for x in (manifest.get("previous_patched_sha256") or [])]
    if g_sha == manifest["patched_sha256"].lower():
        _log("[OK] game.dll уже содержит актуальный патч (SHA-256 подтверждён).")
    elif g_sha == vanilla_sha or g_sha in prev_shas:
        is_upgrade = g_sha in prev_shas
        if not is_upgrade and not os.path.exists(bak_path):
            _log("[1/4] Создаю резервную копию оригинала: game.dll.orig.bak ...")
            shutil.copy2(gdll_path, bak_path)
        _log(f"[2/4] Применяю бинарный патч game.dll ({len(manifest['hunks'])} патч-блоков)...")
        with open(gdll_path, "rb") as f:
            src_bytes = f.read()
        _apply_hunks_and_write_game_dll(gdll_path, src_bytes, manifest, is_upgrade=is_upgrade)
        _log("[OK] game.dll успешно пропатчен и проверен по SHA-256!")
    else:
        # Attempt 1-click safe migration: (A) verified vanilla backup in game folder, or (B) in-RAM revert table
        van_bak = find_vanilla_game_dll_backup(game_dir, vanilla_sha)
        if van_bak:
            _log(f"[1/4] Обнаружен сторонний game.dll, найден чистый бэкап ({os.path.basename(van_bak)}) — выполняю авто-миграцию...")
            _backup_file_copy(game_dir, gdll_path, "game.dll.foreign")
            if os.path.normcase(os.path.abspath(van_bak)) != os.path.normcase(os.path.abspath(bak_path)):
                if not os.path.isfile(bak_path) or sha256_file(bak_path) != vanilla_sha:
                    shutil.copy2(van_bak, bak_path)
            with open(van_bak, "rb") as f:
                vanilla_bytes = f.read()
            _log(f"[2/4] Применяю бинарный патч TWAMP к чистому оригиналу ({len(manifest['hunks'])} патч-блоков)...")
            _apply_hunks_and_write_game_dll(gdll_path, vanilla_bytes, manifest, is_upgrade=False)
            _log("[OK] game.dll перепрошит с чистого бэкапа и проверен по SHA-256!")
        else:
            with open(gdll_path, "rb") as f:
                cur_bytes = f.read()
            reverted = try_revert_foreign_game_dll(cur_bytes, vanilla_sha)
            if reverted is not None:
                vanilla_bytes, prof_name = reverted
                _log(f"[1/4] Обнаружен патч другого лаунчера ({prof_name}) — откатываю game.dll к оригиналу (SHA-256 подтверждён)...")
                _backup_file_copy(game_dir, gdll_path, "game.dll.foreign")
                if not os.path.isfile(bak_path) or sha256_file(bak_path) != vanilla_sha:
                    tmp_bak = bak_path + ".tmp"
                    with open(tmp_bak, "wb") as f:
                        f.write(vanilla_bytes)
                    os.replace(tmp_bak, bak_path)
                    _log("  -> Сохранён восстановленный чистый оригинал: game.dll.orig.bak")
                _log(f"[2/4] Применяю бинарный патч TWAMP ({len(manifest['hunks'])} патч-блоков)...")
                _apply_hunks_and_write_game_dll(gdll_path, vanilla_bytes, manifest, is_upgrade=False)
                _log(f"[OK] Авто-миграция с {prof_name} завершена! game.dll проверен по SHA-256!")
            else:
                raise RuntimeError(
                    "Обнаружена неизвестная модифицированная версия game.dll (не совпадает с оригиналом build 35732, "
                    "нашим патчем и известными профилями авто-миграции, а чистая резервная копия не найдена).\n"
                    "Поместите оригинальный game.dll (build 35732) в папку игры и повторите попытку."
                )

    # 1.5 Clean up any foreign launcher leftovers in data/ and root (wad.pack.revival, *.pack.orig, ad_arma.pack, proxy DLLs)
    if detect_foreign_launcher_tails(game_dir):
        _log("[МИГРАЦИЯ] Очищаю хвосты стороннего лаунчера (data/*.pack, прокси-DLL)...")
        cleanup_foreign_launcher_files(game_dir, progress_cb=_log)

    # 2. Install NetEase-free platform + Voice Chat DLL & twa_mod, and remove legacy NetEase SDK DLLs
    _log("[3/4] Вырезаю NetEase SDK и устанавливаю чистый online_platform_netease.Release.dll (с войс-чатом) + twa_mod...")
    for legacy in LEGACY_NETEASE_DLLS:
        l_path = os.path.join(game_dir, legacy)
        if os.path.isfile(l_path):
            bak = os.path.join(game_dir, f"{legacy}.orig.bak")
            if not os.path.exists(bak) and os.path.getsize(l_path) > 100_000:
                shutil.copy2(l_path, bak)
                _log(f"  -> Сохранён оригинал {legacy}.orig.bak")
            try:
                os.remove(l_path)
                _log(f"  -> Удалён устаревший NetEase модуль: {legacy}")
            except OSError:
                pass

    for fn in COMPANION_FILES:
        src = os.path.join(patch_dir, fn)
        dst = os.path.join(game_dir, fn)
        if not os.path.isfile(src):
            raise FileNotFoundError(f"Отсутствует файл патча: {src}")
        if fn == "online_platform_netease.Release.dll" and os.path.isfile(dst):
            bak = os.path.join(game_dir, f"{fn}.orig.bak")
            if not os.path.exists(bak) and os.path.getsize(dst) < 60_000:
                shutil.copy2(dst, bak)
                _log(f"  -> Сохранён оригинал {fn}.orig.bak")
        shutil.copy2(src, dst)
        _log(f"  -> Установлен {fn}")

    # 3. Write stack_config.json (including built-in UDP voice port)
    _log(f"[4/4] Настраиваю stack_config.json ({server_ip}:{server_port}, voice UDP 55565)...")
    sc_path = os.path.join(game_dir, "stack_config.json")
    with open(sc_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "config_domain": f"{server_ip}:{server_port}",
                "platform": "netease",
                "game_id": "67",
                "voice_udp_port": 55565,
            },
            f,
            indent=2,
        )

    _log("[ГОТОВО] Клиент Total War: Arena полностью очищен от NetEase и настроен для мультиплеера + войс-чата!")
    return inspect_client_patch_status(game_dir)


def restore_vanilla_backup(
    game_dir: str, progress_cb: Callable[[str], None] | None = None
) -> dict[str, Any]:
    def _log(msg: str):
        if progress_cb:
            progress_cb(msg)

    restored = 0
    for fn in ("game.dll", "online_platform_netease.Release.dll", "npl-base.dll", "npl-sdk.dll"):
        for suffix in (".orig.bak", ".bak"):
            bak = os.path.join(game_dir, fn + suffix)
            if os.path.isfile(bak):
                shutil.copy2(bak, os.path.join(game_dir, fn))
                _log(f"Восстановлен {fn} из {fn}{suffix}")
                restored += 1
                break
    # Fallback: if game.dll had no .orig.bak/.bak, try verified vanilla backup or foreign revert table
    if restored == 0:
        manifest = load_patch_manifest()
        vanilla_sha = manifest["vanilla_sha256"].lower()
        gdll = os.path.join(game_dir, "game.dll")
        van_bak = find_vanilla_game_dll_backup(game_dir, vanilla_sha)
        if van_bak:
            shutil.copy2(van_bak, gdll)
            _log(f"Восстановлен game.dll из {os.path.basename(van_bak)}")
            restored += 1
        elif os.path.isfile(gdll) and os.path.getsize(gdll) == VANILLA_GAME_DLL_SIZE:
            with open(gdll, "rb") as f:
                rev = try_revert_foreign_game_dll(f.read(), vanilla_sha)
            if rev is not None:
                van_bytes, prof_name = rev
                tmp = gdll + ".vanilla.tmp"
                with open(tmp, "wb") as f:
                    f.write(van_bytes)
                os.replace(tmp, gdll)
                _log(f"Восстановлен оригинальный game.dll откатом патча {prof_name} (SHA-256 подтверждён)")
                restored += 1
    if restored == 0:
        raise FileNotFoundError("Резервные копии (.orig.bak / .bak) не найдены в папке с игрой.")
    return inspect_client_patch_status(game_dir)


def create_windows_shortcut(
    shortcut_path: str,
    target_path: str,
    working_dir: str,
    arguments: str = "",
    description: str = "Total War: Arena — Open Multiplayer Launcher",
) -> None:
    if sys.platform != "win32":
        return
    os.makedirs(os.path.dirname(shortcut_path), exist_ok=True)
    ico = get_icon_path()

    def _ps_esc(s: str) -> str:
        return s.replace("'", "''")

    ps_lines = [
        "$ws = New-Object -ComObject WScript.Shell;",
        f"$sc = $ws.CreateShortcut('{_ps_esc(shortcut_path)}');",
        f"$sc.TargetPath = '{_ps_esc(target_path)}';",
        f"$sc.WorkingDirectory = '{_ps_esc(working_dir)}';",
        f"$sc.Description = '{_ps_esc(description)}';",
    ]
    if arguments:
        ps_lines.append(f"$sc.Arguments = '{_ps_esc(arguments)}';")
    if ico and os.path.isfile(ico):
        ps_lines.append(f"$sc.IconLocation = '{_ps_esc(ico)},0';")
    ps_lines.append("$sc.Save();")

    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", " ".join(ps_lines)],
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
    )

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
      - `ready`: bool (True when game.dll + all 4 companion files + stack_config are ready)
      - `game_dll`: 'patched' | 'vanilla' | 'custom' | 'missing'
      - `companions`: {filename: 'installed' | 'needs_install'}
      - `stack_config`: bool
      - `has_backup`: bool
    """
    if not is_valid_game_dir(game_dir):
        return {
            "valid": False,
            "ready": False,
            "game_dll": "missing",
            "companions": {fn: "needs_install" for fn in COMPANION_FILES},
            "stack_config": False,
            "has_backup": False,
        }

    manifest = load_patch_manifest()
    patch_dir = get_patch_dir()

    gdll = os.path.join(game_dir, "game.dll")
    g_sha = sha256_file(gdll)
    prev_shas = [str(x).lower() for x in (manifest.get("previous_patched_sha256") or [])]
    if g_sha == manifest["patched_sha256"].lower():
        g_state = "patched"
    elif g_sha == manifest["vanilla_sha256"].lower() or g_sha in prev_shas:
        g_state = "vanilla"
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
    has_bak = os.path.isfile(os.path.join(game_dir, "game.dll.orig.bak")) or os.path.isfile(
        os.path.join(game_dir, "game.dll.bak")
    )

    ready = (
        g_state == "patched"
        and all(v == "installed" for v in comps.values())
        and has_stack
    )
    return {
        "valid": True,
        "ready": ready,
        "game_dll": g_state,
        "companions": comps,
        "stack_config": has_stack,
        "has_backup": has_bak,
    }


def apply_client_patch(
    game_dir: str,
    server_ip: str = "127.0.0.1",
    server_port: int = 8000,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """
    Safely patches a vanilla `Total War: Arena` build 35732 installation (idempotent!).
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

    # 1. Patch game.dll (or verify already patched / upgrade from previous patch revision)
    prev_shas = [str(x).lower() for x in (manifest.get("previous_patched_sha256") or [])]
    if g_sha == manifest["patched_sha256"].lower():
        _log("[OK] game.dll уже содержит актуальный патч (SHA-256 подтверждён).")
    elif g_sha == manifest["vanilla_sha256"].lower() or g_sha in prev_shas:
        is_upgrade = g_sha in prev_shas
        bak_path = os.path.join(game_dir, "game.dll.orig.bak")
        if not is_upgrade and not os.path.exists(bak_path):
            _log("[1/4] Создаю резервную копию оригинала: game.dll.orig.bak ...")
            shutil.copy2(gdll_path, bak_path)
        _log(f"[2/4] Применяю бинарный патч game.dll ({len(manifest['hunks'])} патч-блоков)...")
        with open(gdll_path, "rb") as f:
            buf = bytearray(f.read())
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
        _log("[OK] game.dll успешно пропатчен и проверен по SHA-256!")
    else:
        raise RuntimeError(
            "Обнаружена нестандартная версия game.dll (не совпадает с оригиналом build 35732 и не совпадает с патчем).\n"
            "Чтобы не повредить файлы, патч остановлен. Если у вас есть резервная копия, нажмите «Восстановить оригинал»."
        )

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

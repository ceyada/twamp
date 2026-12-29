"""
Client Launch, Server Mod SHA-256 Sync & `User.script.txt` Manager
(`launcher/process_manager.py`)

Works from ANY folder — `game_dir` is dynamically resolved via `game_patcher.py`.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from typing import Callable

from launcher.game_patcher import ensure_ru_loc_pack_installed
from launcher.i18n import t

SCRIPTS_DIR = os.path.expandvars(r"%appdata%\The Creative Assembly\Arena\scripts")
_SAFE_MOD_RE = re.compile(r"^[A-Za-z0-9_\-\.]+\.pack$")
MOD_CACHE_SUBDIR = "_twa_mod_cache"


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _server_slug(server_ip: str, server_port: int) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", f"{server_ip}_{server_port}").strip("_") or "default"


def _stage_pack_into_data(cache_path: str, live_path: str) -> None:
    """
    Places an active server's cached `.pack` into `<game_dir>/data/` using a fast NTFS hardlink
    when possible (0 extra disk space!) and falling back to a regular file copy.
    """
    if os.path.isfile(live_path):
        try:
            st_c = os.stat(cache_path)
            st_l = os.stat(live_path)
            if st_c.st_ino and st_c.st_ino == st_l.st_ino and st_c.st_dev == st_l.st_dev:
                return
            if st_c.st_size == st_l.st_size and _file_sha256(cache_path) == _file_sha256(live_path):
                return
        except OSError:
            pass
        try:
            os.remove(live_path)
        except OSError:
            pass
    try:
        os.link(cache_path, live_path)
    except OSError:
        shutil.copy2(cache_path, live_path)


def cleanup_inactive_server_mods(game_dir: str, active_local_names: list[str] | set[str] | None = None) -> int:
    """
    Bulletproof per-server mod isolation:
      - Removes ANY `srvmod_*.pack` from `<game_dir>/data/` that does NOT belong to the
        currently launching server (while keeping downloaded copies safely cached inside
        `<game_dir>/data/_twa_mod_cache/<server_slug>/` so switching back is instant!).
      - Guarantees that even `movie`-type (`type=4`) `.pack` mods downloaded from Server A
        can NEVER auto-load or bleed over when connecting to Server B!
    """
    data_pack_dir = os.path.join(game_dir, "data")
    if not os.path.isdir(data_pack_dir):
        return 0
    keep = {str(n).lower() for n in (active_local_names or []) if n}
    removed = 0
    for fname in os.listdir(data_pack_dir):
        low = fname.lower()
        if low.startswith("srvmod_") and low.endswith(".pack") and low not in keep:
            full = os.path.join(data_pack_dir, fname)
            if os.path.isfile(full):
                try:
                    os.remove(full)
                    removed += 1
                except OSError:
                    pass
    return removed


def sync_server_mods(
    game_dir: str,
    server_ip: str,
    server_port: int = 8000,
    progress_cb: Callable[[str], None] | None = None,
    ui_lang: str = "ru",
) -> list[str]:
    """
    Queries `GET http://<ip>:<port>/api/mods/manifest`, compares SHA-256 hashes, downloads
    missing/updated `.pack` files into isolated cache `<game_dir>/data/_twa_mod_cache/<slug>/<filename>`,
    stages ONLY the active server's `.pack` files into `<game_dir>/data/srvmod_<slug>_<filename>`,
    and removes any stale `srvmod_*.pack` from other servers so even `movie`-type packs stay 100% isolated!
    """
    base_url = f"http://{server_ip}:{server_port}"
    try:
        req = urllib.request.Request(
            f"{base_url}/api/mods/manifest",
            headers={"User-Agent": "TWALauncher/3.0"},
        )
        with urllib.request.urlopen(req, timeout=3.0) as res:
            if res.status != 200:
                cleanup_inactive_server_mods(game_dir, [])
                return []
            manifest = json.loads(res.read().decode("utf-8"))
    except Exception:
        cleanup_inactive_server_mods(game_dir, [])
        return []

    if not manifest.get("mods_enabled", True):
        cleanup_inactive_server_mods(game_dir, [])
        return []

    # Optional server-published client Lua frontend script (`twa_mod.lua`) sync!
    clua = manifest.get("client_lua") or {}
    lua_path = os.path.join(game_dir, "twa_mod.lua")
    lua_bak = os.path.join(game_dir, "twa_mod.lua.default")
    from launcher.paths import get_patch_dir

    bundled_lua = os.path.join(get_patch_dir(), "twa_mod.lua")
    if isinstance(clua, dict) and clua.get("enabled") and clua.get("sha256"):
        try:
            if os.path.isfile(bundled_lua):
                shutil.copy2(bundled_lua, lua_bak)
            elif os.path.isfile(lua_path) and not os.path.isfile(lua_bak):
                shutil.copy2(lua_path, lua_bak)
            cur_sha = _file_sha256(lua_path).lower() if os.path.isfile(lua_path) else ""
            if cur_sha != str(clua["sha256"]).lower():
                if progress_cb:
                    progress_cb(t(ui_lang, "sync_lua_msg"))
                req_lua = urllib.request.Request(f"{base_url}/api/mods/client_lua", headers={"User-Agent": "TWALauncher/3.0"})
                with urllib.request.urlopen(req_lua, timeout=15.0) as rl:
                    lua_bytes = rl.read()
                if hashlib.sha256(lua_bytes).hexdigest().lower() == str(clua["sha256"]).lower():
                    with open(lua_path, "wb") as lf:
                        lf.write(lua_bytes)
        except Exception:
            pass
    elif os.path.isfile(bundled_lua):
        try:
            if not os.path.isfile(lua_path) or _file_sha256(lua_path) != _file_sha256(bundled_lua):
                shutil.copy2(bundled_lua, lua_path)
        except Exception:
            pass
    elif os.path.isfile(lua_bak):
        try:
            if not os.path.isfile(lua_path) or _file_sha256(lua_path) != _file_sha256(lua_bak):
                shutil.copy2(lua_bak, lua_path)
        except Exception:
            pass

    mods = manifest.get("mods") or []
    if not isinstance(mods, list) or not mods:
        cleanup_inactive_server_mods(game_dir, [])
        return []

    data_pack_dir = os.path.join(game_dir, "data")
    slug = _server_slug(server_ip, server_port)
    server_cache_dir = os.path.join(data_pack_dir, MOD_CACHE_SUBDIR, slug)
    os.makedirs(server_cache_dir, exist_ok=True)
    mounted: list[str] = []

    for mod in mods:
        fname = str(mod.get("filename") or "")
        expected_sha = str(mod.get("sha256") or "").lower()
        if not _SAFE_MOD_RE.match(fname):
            continue
        cache_path = os.path.join(server_cache_dir, fname)
        local_name = f"srvmod_{slug}_{fname}"
        local_path = os.path.join(data_pack_dir, local_name)

        # Migrate any legacy directly-stored `data/srvmod_<slug>_<fname>` into cache on first run
        if not os.path.isfile(cache_path) and os.path.isfile(local_path):
            try:
                shutil.copy2(local_path, cache_path)
            except OSError:
                pass

        needs_dl = True
        if os.path.isfile(cache_path) and expected_sha:
            try:
                if _file_sha256(cache_path).lower() == expected_sha:
                    needs_dl = False
            except Exception:
                needs_dl = True

        if needs_dl:
            if progress_cb:
                sz_kb = max(1, int(mod.get("size", 0)) // 1024)
                progress_cb(t(ui_lang, "sync_mod_msg", fname=fname, kb=sz_kb))
            dl_url = f"{base_url}/api/mods/download/{fname}"
            tmp_path = f"{cache_path}.tmp"
            req_dl = urllib.request.Request(dl_url, headers={"User-Agent": "TWALauncher/3.0"})
            h = hashlib.sha256()
            with urllib.request.urlopen(req_dl, timeout=60.0) as r, open(tmp_path, "wb") as out:
                while True:
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    h.update(chunk)
            if expected_sha and h.hexdigest().lower() != expected_sha:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
                raise RuntimeError(f"Ошибка проверки SHA-256 при скачивании мода '{fname}'")
            os.replace(tmp_path, cache_path)

        _stage_pack_into_data(cache_path, local_path)
        mounted.append(local_name)

    cleanup_inactive_server_mods(game_dir, mounted)
    return mounted


def write_client_stack_config(
    game_dir: str,
    server_ip: str,
    server_port: int = 8000,
    voice_udp_port: int = 55565,
):
    sc_path = os.path.join(game_dir, "stack_config.json")
    payload = {
        "config_domain": f"{server_ip}:{server_port}",
        "platform": "netease",
        "game_id": "67",
        "voice_udp_port": int(voice_udp_port),
    }
    with open(sc_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def write_user_script_frontend(
    token: str,
    username: str,
    server_ip: str = "127.0.0.1",
    server_port: int = 8000,
    skip_welcome: bool = True,
    mod_packs: list[str] | None = None,
):
    os.makedirs(SCRIPTS_DIR, exist_ok=True)
    user_script_path = os.path.join(SCRIPTS_DIR, "User.script.txt")
    safe_tok = token.replace('"', "")
    safe_name = username.replace('"', "")
    lines = [
        "game_startup_mode front_end;",
        'game_data_stack "local";',
        f'stack_domain "{server_ip}:{server_port}";',
        f'fake_auth_token "{safe_tok}";',
        f'display_name_override "{safe_name}";',
        "PERMANENTLY_SKIP_TUTORIAL true;",
        f"DISABLE_STARTUP_TUTORIAL {'true' if skip_welcome else 'false'};",
    ]
    for mp in mod_packs or []:
        safe_mp = mp.replace('"', "")
        lines.append(f'mod "{safe_mp}";')

    content = "\n".join(lines) + "\n"
    with open(user_script_path, "w", encoding="utf-16le") as f:
        f.write("\ufeff" + content)


def launch_arena_client(
    game_dir: str,
    token: str,
    username: str,
    server_ip: str = "127.0.0.1",
    server_port: int = 8000,
    skip_welcome: bool = True,
    mod_packs: list[str] | None = None,
    voice_udp_port: int = 55565,
    game_language: str = "ru",
) -> subprocess.Popen:
    arena_exe = os.path.join(game_dir, "Arena.exe")
    if not os.path.isfile(arena_exe):
        raise FileNotFoundError(f"Arena.exe not found in {game_dir}")

    # Guarantee strict per-server isolation even if caller didn't run sync_server_mods()
    active_srv_packs = [mp for mp in (mod_packs or []) if str(mp).lower().startswith("srvmod_")]
    cleanup_inactive_server_mods(game_dir, active_srv_packs)

    final_mods: list[str] = []
    if str(game_language or "en").lower() == "ru":
        ru_pack = ensure_ru_loc_pack_installed(game_dir)
        if ru_pack:
            final_mods.append(ru_pack)
    for mp in mod_packs or []:
        if mp and mp not in final_mods:
            final_mods.append(mp)

    write_client_stack_config(game_dir, server_ip, server_port, voice_udp_port=voice_udp_port)
    write_user_script_frontend(
        token=token,
        username=username,
        server_ip=server_ip,
        server_port=server_port,
        skip_welcome=skip_welcome,
        mod_packs=final_mods,
    )

    cmd = [arena_exe, "+auth", token]
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    env = os.environ.copy()
    env["TWA_GAME_DIR"] = game_dir
    env["TWA_SERVER_URL"] = f"http://{server_ip}:{server_port}"
    env["TWA_SESSION_TOKEN"] = token
    env["TWA_GAME_LANG"] = str(game_language or "ru").lower()

    return subprocess.Popen(cmd, cwd=game_dir, creationflags=creationflags, env=env)

"""
Total War: Arena — Master Control Center v2 (`/admin2` & `/api/admin2/*`)
(`server/handlers/admin_v2_handler.py`)

High-level server administration backend:
  - Live Dashboard & XMPP Server Broadcasts
  - Deep Player & Account Management (Ban / Temp-Ban / Unban / Kick / Delete / Password Reset /
    Create Account / Set & +/- Resources / VIP Controls / Player Level 1..500 / Stats & MMR /
    All 25 Commanders Tier 1..10 & Talent Points / All 317 Units & XP / Heal & Reset Profile)
  - Visual Economy Studio (`economy_config.json` Hot Runtime Overlay + `server_config.json` + optional `wad.pack` rebuild)
  - Battle Maps Pool & In-Game News Manager
  - Mod Studio (`.pack` Upload, Enable/Disable, Metadata, Online PFH4/PFH5 Inspector & PFH5 Mod Builder)
  - Hot-Reload Python Plugin IDE & Client Frontend Lua (`twa_mod.lua`) Editor
  - Live Server Logs, Admin Audit Trail & Safe SQLite Online Backups
"""

import asyncio
import base64
import json
import logging
import os
import platform
import sqlite3
import sys
import tempfile
import time
from typing import Any
from aiohttp import web

from server.config import (
    BASE_DIR,
    DATA_DIR,
    SERVER_CONFIG_PATH,
    SERVER_DIR,
    get_catalog_meta,
    load_server_config,
)
import server.db.database as db_mod
from server.handlers.auth_handler import read_json_body
from server.handlers.mods_handler import (
    build_pfh5_mod_pack,
    delete_mod,
    get_mods_dir,
    inspect_pack_file,
    list_server_mods,
    save_uploaded_mod,
    update_mod_meta,
)
from server.handlers.monetization_handler import _check_admin_auth
from server.plugin_manager import KNOWN_HOOKS, plugin_manager
from server.shop_runtime import (
    invalidate_runtime_overlay,
    load_economy_config,
    load_shop_config,
    save_economy_config,
    save_shop_config,
)

logger = logging.getLogger("twa.admin2")

ADMIN_UI_DIR = os.path.join(SERVER_DIR, "admin_ui")
SERVER_START_TIME = time.time()


def _client_ip(request: web.Request) -> str:
    xff = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    return xff or str(request.remote or "")


def _find_wad_path() -> str | None:
    for cand in (
        os.path.join(BASE_DIR, "data", "wad.pack"),
        os.path.join(os.path.dirname(BASE_DIR), "data", "wad.pack"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def _get_process_memory_mb() -> float:
    try:
        if os.name == "nt":
            import ctypes
            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]
            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi = ctypes.windll.psapi
            psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_bool
            hproc = k32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
                return round(pmc.WorkingSetSize / (1024 * 1024), 1)
        else:
            with open("/proc/self/status", "r", encoding="utf-8") as f:
                for ln in f:
                    if ln.startswith("VmRSS:"):
                        kb = int(ln.split()[1])
                        return round(kb / 1024.0, 1)
    except Exception:
        pass
    return 0.0


# ------------------------------------------------------------------
# Static UI Serving (`/admin2`, `/admin2/assets/*`)
# ------------------------------------------------------------------
async def handle_admin2_page(request: web.Request) -> web.Response:
    idx = os.path.join(ADMIN_UI_DIR, "index.html")
    if not os.path.isfile(idx):
        return web.Response(text="Admin v2 UI not found", status=404)
    return web.FileResponse(idx, headers={"Cache-Control": "no-cache"})


async def handle_admin2_asset(request: web.Request) -> web.Response:
    fname = os.path.basename(str(request.match_info.get("filename") or ""))
    if fname not in ("app.css", "app.js", "i18n.js"):
        return web.Response(text="Not found", status=404)
    full = os.path.join(ADMIN_UI_DIR, fname)
    if not os.path.isfile(full):
        return web.Response(text="Not found", status=404)
    ctype = "text/css" if fname.endswith(".css") else "application/javascript"
    with open(full, "rb") as f:
        raw = f.read()
    return web.Response(body=raw, content_type=ctype, charset="utf-8", headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------
# 1. Dashboard & Live Broadcast
# ------------------------------------------------------------------
async def handle_admin2_dashboard(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    cfg = load_server_config()
    xmpp = request.app.get("xmpp")
    relay = request.app.get("relay")
    mm = request.app.get("matchmaker")
    cb = request.app.get("custom_battles")
    voice = request.app.get("voice")

    online_ids = sorted(xmpp.online_user_ids()) if xmpp else []
    online_list = []
    for uid_s in online_ids:
        acc = db_mod.db.get_account_by_id(uid_s) if uid_s.isdigit() else None
        online_list.append(
            {
                "user_id": uid_s,
                "username": acc["username"] if acc else f"User#{uid_s}",
                "display_name": acc["display_name"] if acc else f"User#{uid_s}",
            }
        )

    active_battles = relay.active_battles_list() if relay else []
    queue_counts = mm.get_queue_counts() if mm else {"players": 0, "territory": 0, "annihilation": 0}
    custom_lobbies = []
    if cb and hasattr(cb, "games"):
        for gid, g in list(cb.games.items()):
            custom_lobbies.append(
                {
                    "game_id": str(gid),
                    "name": getattr(g, "name", f"Lobby #{gid}"),
                    "map": getattr(g, "map_key", ""),
                    "players": len(getattr(g, "players", {})),
                }
            )

    voice_rooms = len(getattr(voice, "rooms", {})) if voice else 0
    beacon = request.app.get("beacon")
    summary = db_mod.db.get_monetization_summary()
    mods_all = list_server_mods(include_disabled=True)
    plugins_all = plugin_manager.list_plugins()
    db_size_kb = round(os.path.getsize(db_mod.db.db_path) / 1024.0, 1) if os.path.isfile(db_mod.db.db_path) else 0.0

    return web.json_response(
        {
            "status": "ok",
            "server_name": cfg.get("server_name", "Total War: Arena Server"),
            "motd": cfg.get("motd", ""),
            "region": cfg.get("region", "global"),
            "password_protected": bool(str(cfg.get("server_password") or "")),
            "beacon": beacon.get_status() if beacon else {
                "enabled": bool(cfg.get("beacon_enabled", True)),
                "marker": str(cfg.get("beacon_marker") or "twamp-server-beacon-v1"),
                "announced_nodes": 0,
                "lan_active": False,
            },
            "uptime_sec": int(time.time() - SERVER_START_TIME),
            "online_count": len(online_list),
            "online_players": online_list,
            "queue": queue_counts,
            "active_battles": active_battles,
            "custom_lobbies": custom_lobbies,
            "voice_rooms": voice_rooms,
            "mods_total": len(mods_all),
            "mods_enabled_count": sum(1 for m in mods_all if m.get("enabled")),
            "plugins_total": len(plugins_all),
            "plugins_active_count": sum(1 for p in plugins_all if p.get("active")),
            "client_lua_enabled": bool(cfg.get("client_lua_enabled", False)),
            "summary": summary,
            "system": {
                "os": f"{platform.system()} {platform.release()}",
                "python": platform.python_version(),
                "ram_mb": _get_process_memory_mb(),
                "db_size_kb": db_size_kb,
                "wad_available": _find_wad_path() is not None,
            },
        }
    )


async def handle_admin2_broadcast(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    text = str(body.get("message") or body.get("text") or "").strip()
    sender = str(body.get("sender") or "SERVER").strip()[:24] or "SERVER"
    if not text:
        return web.json_response({"status": "error", "message": "Введите текст объявления."}, status=400)
    xmpp = request.app.get("xmpp")
    delivered = await xmpp.broadcast_system_message(text, sender_nick=sender) if xmpp else 0
    if body.get("also_save_news"):
        db_mod.db.create_server_news(title=f"[{sender}] Объявление", content=text, pinned=False)
    db_mod.db.log_admin_action("broadcast", "all", {"sender": sender, "text": text, "delivered": delivered}, _client_ip(request))
    return web.json_response({"status": "ok", "delivered": delivered})


# ------------------------------------------------------------------
# 2. Deep Player & Account Management
# ------------------------------------------------------------------
async def handle_admin2_players_list(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    q = (request.query.get("q") or "").strip()
    filt = (request.query.get("filter") or "all").strip().lower()
    xmpp = request.app.get("xmpp")
    online_ids = xmpp.online_user_ids() if xmpp else set()

    players = db_mod.db.list_players_admin(search=q, limit=250, filt="all" if filt == "online" else filt)
    for p in players:
        p["online"] = str(p["user_id"]) in online_ids
    if filt == "online":
        players = [p for p in players if p["online"]]
    return web.json_response({"status": "ok", "players": players, "total": len(players)})


async def handle_admin2_player_create(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    try:
        det = db_mod.db.create_account_admin(
            username=str(body.get("username") or ""),
            password=str(body.get("password") or ""),
            display_name=str(body.get("display_name") or ""),
            role=str(body.get("role") or "player"),
            gold=body.get("gold") if body.get("gold") not in ("", None) else None,
            silver=body.get("silver") if body.get("silver") not in ("", None) else None,
            free_xp=body.get("free_xp") if body.get("free_xp") not in ("", None) else None,
            vip_days=body.get("vip_days") if body.get("vip_days") not in ("", None) else None,
        )
        db_mod.db.log_admin_action("create_account", det["username"], {"user_id": det["user_id"], "role": det["role"]}, _client_ip(request))
        return web.json_response({"status": "ok", "player": det})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_player_detail(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    uid_s = str(request.match_info.get("uid") or "")
    if not uid_s.isdigit():
        return web.json_response({"status": "error", "message": "Некорректный ID игрока."}, status=400)
    try:
        det = db_mod.db.get_player_detail_admin(int(uid_s))
        xmpp = request.app.get("xmpp")
        det["online"] = xmpp.is_user_online(uid_s) if xmpp else False
        return web.json_response({"status": "ok", "player": det})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=404)


async def handle_admin2_player_update(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    uid_s = str(request.match_info.get("uid") or "")
    if not uid_s.isdigit():
        return web.json_response({"status": "error", "message": "Некорректный ID игрока."}, status=400)
    body = await read_json_body(request)
    try:
        MAX_CUR = 9_000_000_000_000  # Keep well within SQLite signed 64-bit INTEGER even after x100 cents scaling

        def _opt_int(k, max_abs=MAX_CUR):
            v = body.get(k)
            if v in (None, ""):
                return None
            iv = int(v)
            return max(-max_abs, min(max_abs, iv))

        def _delta_int(k, max_abs=MAX_CUR):
            iv = int(body.get(k) or 0)
            return max(-max_abs, min(max_abs, iv))

        def _opt_float(k, max_abs=36500.0):
            v = body.get(k)
            if v in (None, ""):
                return None
            fv = float(v)
            return max(-max_abs, min(max_abs, fv))

        det = db_mod.db.update_player_admin(
            int(uid_s),
            display_name=body.get("display_name") if "display_name" in body else None,
            role=body.get("role") if "role" in body else None,
            admin_notes=body.get("admin_notes") if "admin_notes" in body else None,
            set_gold=_opt_int("set_gold"),
            set_silver=_opt_int("set_silver"),
            set_free_xp=_opt_int("set_free_xp"),
            set_vip_days=_opt_float("set_vip_days"),
            clear_vip=bool(body.get("clear_vip", False)),
            delta_gold=_delta_int("delta_gold"),
            delta_silver=_delta_int("delta_silver"),
            delta_free_xp=_delta_int("delta_free_xp"),
            delta_vip_days=max(-36500.0, min(36500.0, float(body.get("delta_vip_days") or 0))),
            player_level=_opt_int("player_level", max_abs=500),
            stats=body.get("stats") if isinstance(body.get("stats"), dict) else None,
            note=str(body.get("note") or "Админка v2"),
        )
        db_mod.db.log_admin_action("update_player", uid_s, body, _client_ip(request))
        return web.json_response({"status": "ok", "player": det})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_player_password(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    uid_s = str(request.match_info.get("uid") or "")
    body = await read_json_body(request)
    try:
        res = db_mod.db.reset_account_password(int(uid_s), str(body.get("password") or ""))
        db_mod.db.log_admin_action("reset_password", uid_s, {"username": res["username"]}, _client_ip(request))
        return web.json_response({"status": "ok", **res})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_player_ban(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    uid_s = str(request.match_info.get("uid") or "")
    body = await read_json_body(request)
    reason = str(body.get("reason") or "Нарушение правил сервера").strip()
    hours = float(body.get("duration_hours") or 0)
    try:
        res = db_mod.db.ban_account(int(uid_s), reason=reason, duration_hours=hours)
        xmpp = request.app.get("xmpp")
        kicked = await xmpp.kick_user(uid_s, reason=f"Вы заблокированы: {reason}") if xmpp else 0
        db_mod.db.log_admin_action("ban_player", uid_s, {"reason": reason, "duration_hours": hours, "kicked": kicked}, _client_ip(request))
        return web.json_response({"status": "ok", **res, "kicked_sessions": kicked})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=404)


async def handle_admin2_player_unban(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    uid_s = str(request.match_info.get("uid") or "")
    try:
        res = db_mod.db.unban_account(int(uid_s))
        db_mod.db.log_admin_action("unban_player", uid_s, {}, _client_ip(request))
        return web.json_response({"status": "ok", **res})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=404)


async def handle_admin2_player_kick(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    uid_s = str(request.match_info.get("uid") or "")
    body = await read_json_body(request)
    reason = str(body.get("reason") or "Отключён администратором").strip()
    revoked = db_mod.db.revoke_user_sessions(int(uid_s)) if uid_s.isdigit() else 0
    xmpp = request.app.get("xmpp")
    kicked = await xmpp.kick_user(uid_s, reason=reason) if xmpp else 0
    db_mod.db.log_admin_action("kick_player", uid_s, {"reason": reason, "kicked": kicked, "revoked": revoked}, _client_ip(request))
    return web.json_response({"status": "ok", "kicked_sessions": kicked, "revoked_tokens": revoked})


async def handle_admin2_player_delete(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    uid_s = str(request.match_info.get("uid") or "")
    try:
        xmpp = request.app.get("xmpp")
        if xmpp:
            await xmpp.kick_user(uid_s, reason="Аккаунт удалён администратором")
        res = db_mod.db.delete_account(int(uid_s))
        db_mod.db.log_admin_action("delete_account", uid_s, {"username": res["username"]}, _client_ip(request))
        return web.json_response({"status": "ok", **res})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=404)


async def handle_admin2_player_commander(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    uid_s = str(request.match_info.get("uid") or "")
    body = await read_json_body(request)
    try:
        det = db_mod.db.admin_modify_commander(
            int(uid_s),
            commander_key=str(body.get("commander_key") or ""),
            action=str(body.get("action") or "update"),
            tier=int(body["tier"]) if body.get("tier") not in (None, "") else None,
            talent_points=int(body["talent_points"]) if body.get("talent_points") not in (None, "") else None,
            commander_xp=int(body["commander_xp"]) if body.get("commander_xp") not in (None, "") else None,
        )
        db_mod.db.log_admin_action("modify_commander", uid_s, body, _client_ip(request))
        return web.json_response({"status": "ok", "player": det})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_player_unit(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    uid_s = str(request.match_info.get("uid") or "")
    body = await read_json_body(request)
    try:
        det = db_mod.db.admin_modify_unit(
            int(uid_s),
            unit_key=str(body.get("unit_key") or ""),
            action=str(body.get("action") or "grant"),
            unit_xp=int(body["unit_xp"]) if body.get("unit_xp") not in (None, "") else None,
            faction=str(body.get("faction") or ""),
        )
        db_mod.db.log_admin_action("modify_unit", uid_s, body, _client_ip(request))
        return web.json_response({"status": "ok", "player": det})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_player_profile_action(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    uid_s = str(request.match_info.get("uid") or "")
    body = await read_json_body(request)
    act = str(body.get("action") or "heal").lower()
    try:
        det = db_mod.db.admin_heal_or_reset_profile(int(uid_s), reset=(act == "reset"))
        db_mod.db.log_admin_action(f"profile_{act}", uid_s, {}, _client_ip(request))
        return web.json_response({"status": "ok", "player": det})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


# ------------------------------------------------------------------
# 3. Economy Studio, Maps Pool & In-Game News
# ------------------------------------------------------------------
async def handle_admin2_economy_get(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    meta = get_catalog_meta()
    srv = load_server_config()
    return web.json_response(
        {
            "status": "ok",
            "economy_config": load_economy_config(),
            "shop_config": load_shop_config(),
            "server_config": srv,
            "wad_available": _find_wad_path() is not None,
            "catalog_stats": {
                "commanders": len(meta.get("commanders", {})),
                "units": len(meta.get("units", {})),
                "maps": len(meta.get("maps", [])),
                "commander_keys": sorted(meta.get("commanders", {}).keys()),
            },
        }
    )


async def handle_admin2_economy_save(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    saved = []
    if isinstance(body.get("economy_config"), dict):
        save_economy_config(body["economy_config"])
        saved.append("economy_config")
    if isinstance(body.get("shop_config"), dict):
        save_shop_config(body["shop_config"])
        saved.append("shop_config")
    if isinstance(body.get("server_config"), dict):
        cur = load_server_config()
        for k, v in body["server_config"].items():
            if k == "monetization" and isinstance(v, dict):
                cur_m = dict(cur.get("monetization") or {})
                cur_m.update(v)
                cur["monetization"] = cur_m
            elif k == "maintenance" and isinstance(v, dict):
                cur_mt = dict(cur.get("maintenance") or {})
                cur_mt.update(v)
                cur["maintenance"] = cur_mt
            else:
                cur[k] = v
        with open(SERVER_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cur, f, indent=2, ensure_ascii=False)
        saved.append("server_config")
    invalidate_runtime_overlay()
    db_mod.db.log_admin_action("save_economy_config", ",".join(saved), {"saved": saved}, _client_ip(request))
    return web.json_response({"status": "ok", "saved": saved})


async def handle_admin2_economy_rebuild(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    if not _find_wad_path():
        return web.json_response(
            {"status": "error", "message": "wad.pack не найден на этом сервере. Hot-overlay economy_config.json уже применяется автоматически без wad.pack!"},
            status=400,
        )
    gen_script = os.path.join(SERVER_DIR, "tools", "generate_game_data.py")
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        gen_script,
        cwd=BASE_DIR,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out_b, _ = await proc.communicate()
    out_txt = out_b.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        return web.json_response({"status": "error", "message": out_txt[-1500:]}, status=500)
    invalidate_runtime_overlay()
    db_mod.db.log_admin_action("rebuild_game_data", "wad.pack", {"returncode": 0}, _client_ip(request))
    return web.json_response({"status": "ok", "output": out_txt[-2000:]})


async def handle_admin2_maps_get(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    maps_path = os.path.join(DATA_DIR, "maps.json")
    all_maps = []
    if os.path.isfile(maps_path):
        with open(maps_path, "r", encoding="utf-8") as f:
            all_maps = json.load(f).get("maps") or []
    cfg = load_server_config()
    mp = cfg.get("maps_pool") or {}
    disabled = set(mp.get("disabled_maps") or [])
    default_map = str(mp.get("default_map") or (all_maps[0]["key"] if all_maps else "rubicon_territory"))
    out = [
        {
            "key": m["key"],
            "enabled": m["key"] not in disabled,
            "is_default": m["key"] == default_map,
        }
        for m in all_maps
    ]
    return web.json_response({"status": "ok", "default_map": default_map, "maps": out})


async def handle_admin2_maps_save(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    disabled = [str(x) for x in (body.get("disabled_maps") or [])]
    default_map = str(body.get("default_map") or "").strip()
    cfg = load_server_config()
    cfg["maps_pool"] = {"disabled_maps": disabled, "default_map": default_map}
    with open(SERVER_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    invalidate_runtime_overlay()
    db_mod.db.log_admin_action("save_maps_pool", default_map, {"disabled_count": len(disabled)}, _client_ip(request))
    return web.json_response({"status": "ok", "maps_pool": cfg["maps_pool"]})


async def handle_admin2_news_list(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    return web.json_response({"status": "ok", "news": db_mod.db.list_server_news()})


async def handle_admin2_news_create(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    try:
        item = db_mod.db.create_server_news(
            title=str(body.get("title") or ""),
            content=str(body.get("content") or ""),
            url=str(body.get("url") or ""),
            pinned=bool(body.get("pinned", False)),
        )
        db_mod.db.log_admin_action("create_news", str(item["id"]), {"title": item["title"]}, _client_ip(request))
        return web.json_response({"status": "ok", "item": item})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_news_delete(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    nid = str(request.match_info.get("id") or "")
    deleted = db_mod.db.delete_server_news(int(nid)) if nid.isdigit() else False
    db_mod.db.log_admin_action("delete_news", nid, {"deleted": deleted}, _client_ip(request))
    return web.json_response({"status": "ok", "deleted": deleted})


# ------------------------------------------------------------------
# 4. Mods & Content Studio (`.pack` Upload, Inspect, PFH5 Builder)
# ------------------------------------------------------------------
async def handle_admin2_mods_list(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    cfg = load_server_config()
    return web.json_response(
        {
            "status": "ok",
            "mods_enabled": bool(cfg.get("mods_enabled", True)),
            "mods_dir": get_mods_dir(),
            "mods": list_server_mods(include_disabled=True),
        }
    )


async def handle_admin2_mods_upload(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    try:
        ctype = (request.content_type or "").lower()
        if "multipart" in ctype:
            reader = await request.multipart()
            fname, raw_bytes, desc, ver, req = "", b"", "", "1.0", True
            while True:
                part = await reader.next()
                if part is None:
                    break
                if part.name == "file":
                    fname = part.filename or ""
                    raw_bytes = await part.read()
                elif part.name == "description":
                    desc = (await part.text()).strip()
                elif part.name == "version":
                    ver = (await part.text()).strip() or "1.0"
                elif part.name == "required":
                    req = (await part.text()).strip().lower() not in ("0", "false", "no")
        else:
            body = await read_json_body(request)
            fname = str(body.get("filename") or "")
            raw_bytes = base64.b64decode(str(body.get("content_base64") or ""))
            desc = str(body.get("description") or "")
            ver = str(body.get("version") or "1.0")
            req = bool(body.get("required", True))
        info = save_uploaded_mod(fname, raw_bytes, description=desc, version=ver, required=req)
        db_mod.db.log_admin_action("upload_mod", info["filename"], {"size": info["size"]}, _client_ip(request))
        return web.json_response({"status": "ok", "mod": info})
    except Exception as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_mods_build(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    try:
        entries: list[tuple[str, bytes]] = []
        for fobj in (body.get("files") or []):
            if not isinstance(fobj, dict):
                continue
            p = str(fobj.get("path") or "").strip()
            if fobj.get("content_base64"):
                b = base64.b64decode(str(fobj["content_base64"]))
            else:
                b = str(fobj.get("content") or "").encode("utf-8")
            entries.append((p, b))
        res = build_pfh5_mod_pack(
            filename=str(body.get("filename") or ""),
            files=entries,
            description=str(body.get("description") or ""),
            version=str(body.get("version") or "1.0"),
            required=bool(body.get("required", True)),
        )
        db_mod.db.log_admin_action("build_pfh5_mod", res["filename"], {"files": res["files_count"]}, _client_ip(request))
        return web.json_response({"status": "ok", "mod": res})
    except Exception as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_mods_meta(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    fname = str(request.match_info.get("filename") or "")
    body = await read_json_body(request)
    try:
        info = update_mod_meta(fname, body)
        db_mod.db.log_admin_action("update_mod_meta", fname, body, _client_ip(request))
        return web.json_response({"status": "ok", "mod": info})
    except Exception as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_mods_inspect(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    fname = os.path.basename(str(request.match_info.get("filename") or ""))
    full = os.path.join(get_mods_dir(), fname)
    try:
        info = inspect_pack_file(full)
        return web.json_response({"status": "ok", "pack": info})
    except Exception as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_mods_delete(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    fname = str(request.match_info.get("filename") or "")
    try:
        deleted = delete_mod(fname)
        db_mod.db.log_admin_action("delete_mod", fname, {"deleted": deleted}, _client_ip(request))
        return web.json_response({"status": "ok", "deleted": deleted})
    except Exception as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


# ------------------------------------------------------------------
# 5. Server Python Plugins & Client Frontend Lua (`twa_mod.lua`)
# ------------------------------------------------------------------
async def handle_admin2_plugins_list(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    return web.json_response(
        {
            "status": "ok",
            "plugins": plugin_manager.list_plugins(),
            "known_hooks": list(KNOWN_HOOKS),
            "console": list(plugin_manager.global_logs)[-80:],
        }
    )


async def handle_admin2_plugin_get(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    name = str(request.match_info.get("name") or "")
    try:
        return web.json_response({"status": "ok", "plugin": plugin_manager.get_plugin_code(name)})
    except Exception as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=404)


async def handle_admin2_plugin_save(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    try:
        info = plugin_manager.save_plugin_code(
            name=str(body.get("name") or ""),
            code=str(body.get("code") or ""),
            enabled=body.get("enabled") if "enabled" in body else None,
            config=body.get("config") if isinstance(body.get("config"), dict) else None,
        )
        db_mod.db.log_admin_action("save_plugin", info["id"], {"enabled": info["enabled"]}, _client_ip(request))
        return web.json_response({"status": "ok", "plugin": info})
    except SyntaxError as se:
        return web.json_response(
            {"status": "error", "message": f"Синтаксическая ошибка Python (строка {se.lineno}): {se.msg}"},
            status=400,
        )
    except Exception as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_plugin_toggle(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    name = str(request.match_info.get("name") or "")
    body = await read_json_body(request)
    try:
        info = plugin_manager.set_enabled(name, bool(body.get("enabled", False)))
        db_mod.db.log_admin_action("toggle_plugin", name, {"enabled": info["enabled"]}, _client_ip(request))
        return web.json_response({"status": "ok", "plugin": info})
    except Exception as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_plugin_reload(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    name = str(request.match_info.get("name") or "")
    try:
        info = plugin_manager.reload_plugin(name)
        db_mod.db.log_admin_action("reload_plugin", name, {"active": info["active"]}, _client_ip(request))
        return web.json_response({"status": "ok", "plugin": info})
    except Exception as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_plugin_delete(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    name = str(request.match_info.get("name") or "")
    try:
        deleted = plugin_manager.delete_plugin(name)
        db_mod.db.log_admin_action("delete_plugin", name, {"deleted": deleted}, _client_ip(request))
        return web.json_response({"status": "ok", "deleted": deleted})
    except Exception as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin2_client_lua_get(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    return web.json_response({"status": "ok", "client_lua": plugin_manager.get_client_lua()})


async def handle_admin2_client_lua_save(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    info = plugin_manager.save_client_lua(
        code=str(body.get("code") or ""),
        enabled=body.get("enabled") if "enabled" in body else None,
    )
    db_mod.db.log_admin_action("save_client_lua", "client_twa_mod.lua", {"enabled": info["enabled"], "size": info["size"]}, _client_ip(request))
    return web.json_response({"status": "ok", "client_lua": info})


# ------------------------------------------------------------------
# 6. Live Server Logs, Audit Log & Online SQLite DB Backup
# ------------------------------------------------------------------
async def handle_admin2_logs(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    limit = max(20, min(1000, int(request.query.get("lines") or 250)))
    level = (request.query.get("level") or "ALL").upper()
    q = (request.query.get("q") or "").strip().lower()

    log_dir = os.environ.get("TWA_LOG_DIR") or BASE_DIR
    candidates = [
        os.path.join(log_dir, "server.log"),
        os.path.join(BASE_DIR, "server.log"),
        os.path.join(SERVER_DIR, "server.log"),
    ]
    log_path = next((p for p in candidates if os.path.isfile(p)), "")
    lines: list[str] = []
    if log_path:
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                raw_lines = f.readlines()[-2000:]
            for ln in raw_lines:
                s = ln.rstrip("\r\n")
                if level != "ALL" and f"[{level}]" not in s:
                    continue
                if q and q not in s.lower():
                    continue
                lines.append(s)
            lines = lines[-limit:]
        except Exception as ex:
            lines = [f"[ERROR reading log] {ex}"]
    return web.json_response({"status": "ok", "log_path": log_path, "lines": lines})


async def handle_admin2_audit(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    return web.json_response({"status": "ok", "audit": db_mod.db.get_admin_audit_log(limit=250)})


async def handle_admin2_security_bans(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    from server.security import BAN_DURATIONS_SEC, FAILS_PER_BAN, ip_guard
    return web.json_response(
        {
            "status": "ok",
            "fails_per_ban": FAILS_PER_BAN,
            "ban_durations_sec": list(BAN_DURATIONS_SEC),
            "records": ip_guard.list_records(),
        }
    )


async def handle_admin2_security_unban(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    from server.security import ip_guard
    body = await read_json_body(request)
    if body.get("clear_all"):
        cnt = ip_guard.clear_all()
        db_mod.db.log_admin_action("security_unban_all", "*", {"cleared": cnt}, _client_ip(request))
        return web.json_response({"status": "ok", "cleared": cnt})
    ip = str(body.get("ip") or "").strip()
    if not ip:
        return web.json_response({"status": "error", "message": "ip is required"}, status=400)
    removed = ip_guard.unban_ip(ip)
    db_mod.db.log_admin_action("security_unban_ip", ip, {"removed": removed}, _client_ip(request))
    return web.json_response({"status": "ok", "ip": ip, "removed": removed})


def _current_log_path() -> str:
    log_dir = os.environ.get("TWA_LOG_DIR") or SERVER_DIR
    return os.path.join(log_dir, "server.log")


async def handle_admin2_maintenance_get(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    cfg = load_server_config()
    maint = cfg.get("maintenance") or {}
    storage = db_mod.db.get_storage_stats(log_path=_current_log_path())
    return web.json_response({"status": "ok", "maintenance": maint, "storage": storage})


async def handle_admin2_maintenance_save(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    cur = load_server_config()
    maint = dict(cur.get("maintenance") or {})

    def _clamp_int(key: str, lo: int, hi: int, default: int) -> int:
        if key not in body or body.get(key) in (None, ""):
            return int(maint.get(key, default))
        return max(lo, min(hi, int(body[key])))

    if "auto_cleanup_enabled" in body:
        maint["auto_cleanup_enabled"] = bool(body["auto_cleanup_enabled"])
    maint["cleanup_interval_minutes"] = _clamp_int("cleanup_interval_minutes", 5, 1440, 60)
    maint["log_max_mb"] = _clamp_int("log_max_mb", 1, 500, 10)
    maint["log_backup_count"] = _clamp_int("log_backup_count", 0, 20, 3)
    maint["battle_results_retention_days"] = _clamp_int("battle_results_retention_days", 0, 3650, 14)
    maint["replays_retention_days"] = _clamp_int("replays_retention_days", 0, 3650, 30)
    maint["replays_max_per_player"] = _clamp_int("replays_max_per_player", 0, 5000, 50)
    maint["sessions_retention_days"] = _clamp_int("sessions_retention_days", 0, 3650, 30)
    maint["sessions_max_per_player"] = _clamp_int("sessions_max_per_player", 0, 200, 5)
    maint["audit_log_retention_days"] = _clamp_int("audit_log_retention_days", 0, 3650, 90)

    cur["maintenance"] = maint
    with open(SERVER_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cur, f, indent=2, ensure_ascii=False)

    try:
        from server.run_server import apply_log_rotation_settings
        apply_log_rotation_settings(maint)
    except Exception:
        pass

    db_mod.db.log_admin_action("save_maintenance", "server_config.json", maint, _client_ip(request))
    storage = db_mod.db.get_storage_stats(log_path=_current_log_path())
    return web.json_response({"status": "ok", "maintenance": maint, "storage": storage})


async def handle_admin2_maintenance_run(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    vacuum = bool(body.get("vacuum", False))
    cfg = load_server_config()
    maint = cfg.get("maintenance") or {}
    report = await asyncio.to_thread(db_mod.db.run_maintenance_cleanup, maint, vacuum=vacuum)
    db_mod.db.log_admin_action("run_maintenance_cleanup", "arena.db", report, _client_ip(request))
    storage = db_mod.db.get_storage_stats(log_path=_current_log_path())
    return web.json_response({"status": "ok", "report": report, "storage": storage})


async def handle_admin2_backup_db(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    tmp_fd, tmp_path = tempfile.mkstemp(prefix="twa_backup_", suffix=".db")
    os.close(tmp_fd)
    try:
        src = sqlite3.connect(db_mod.db.db_path)
        dst = sqlite3.connect(tmp_path)
        src.backup(dst)
        dst.close()
        src.close()
        with open(tmp_path, "rb") as f:
            raw = f.read()
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    fname = f"arena_backup_{stamp}.db"
    db_mod.db.log_admin_action("download_db_backup", fname, {"bytes": len(raw)}, _client_ip(request))
    return web.Response(
        body=raw,
        content_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


async def handle_admin2_updates_get(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    from server.updater import server_updater

    return web.json_response({"status": "ok", **server_updater.get_status()})


async def handle_admin2_updates_config(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    from server.updater import DEFAULT_GITHUB_REPO, server_updater

    body = await read_json_body(request)
    cur = load_server_config()
    u = dict(cur.get("updates") or {})
    if "repo" in body:
        r_str = str(body.get("repo") or "").strip().strip("/")
        if r_str and "/" in r_str:
            u["repo"] = r_str
        else:
            u["repo"] = DEFAULT_GITHUB_REPO
    if "auto_check_enabled" in body:
        u["auto_check_enabled"] = bool(body["auto_check_enabled"])
    if "auto_install_enabled" in body:
        u["auto_install_enabled"] = bool(body["auto_install_enabled"])
    if "wait_for_empty_battles" in body:
        u["wait_for_empty_battles"] = bool(body["wait_for_empty_battles"])
    if "check_interval_minutes" in body and body.get("check_interval_minutes") not in (None, ""):
        u["check_interval_minutes"] = max(10, min(1440, int(body["check_interval_minutes"])))

    cur["updates"] = u
    with open(SERVER_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cur, f, indent=2, ensure_ascii=False)
    db_mod.db.log_admin_action("save_updates_config", "server_config.json", u, _client_ip(request))
    return web.json_response({"status": "ok", **server_updater.get_status()})


async def handle_admin2_updates_check(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    from server.updater import server_updater

    st = await asyncio.to_thread(server_updater.check_latest_sync)
    return web.json_response({"status": "ok", **st})


async def handle_admin2_updates_apply(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    from server.updater import server_updater, trigger_clean_restart

    body = await read_json_body(request)
    force = bool(body.get("force", False))
    target_tag = str(body.get("tag") or "").strip() or None
    relay = request.app.get("relay")
    active_cnt = len(relay.active_battles_list()) if relay else 0
    if not force and server_updater.get_config().get("wait_for_empty_battles", True) and active_cnt > 0:
        return web.json_response(
            {
                "status": "error",
                "active_battles": active_cnt,
                "message": f"Сейчас идёт {active_cnt} активных боёв. Дождитесь завершения или включите принудительное обновление.",
            },
            status=409,
        )

    res = await asyncio.to_thread(server_updater.apply_update_sync, target_tag, force)
    db_mod.db.log_admin_action("apply_github_update", str(res.get("tag") or ""), res, _client_ip(request))
    if not res.get("ok"):
        return web.json_response({"status": "error", **res}, status=500)
    if res.get("restart_required") and not bool(body.get("no_restart", False)):
        trigger_clean_restart(delay_sec=1.2)
    return web.json_response({"status": "ok", **res, **server_updater.get_status()})

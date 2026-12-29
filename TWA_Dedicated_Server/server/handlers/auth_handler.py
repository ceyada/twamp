"""
Authentication, Session Resolution, Launcher API & `twa_mod` Status Handler
(`server/handlers/auth_handler.py`)

Strictly NO currency modification / cheat endpoints exist here.
"""

import hmac
import json
import time
from typing import Any
from aiohttp import web

from server.config import get_catalog_meta, load_server_config, resolve_public_host
from server.db.database import db
from server.handlers.mods_handler import list_server_mods
from server.maps_catalog import (
    ALL_BASE_KEYS,
    get_allowed_battle_modes,
    get_enabled_base_mask,
    get_public_maps_payload,
    mask_to_hex,
)
from server.security import (
    check_ip_rate_limit,
    get_client_ip,
    ip_guard,
    make_rate_limit_response,
)

# Fallback IP -> token mapping for initial client requests that do not carry a token yet
ACTIVE_IP_TOKENS: dict[str, str] = {}
LAST_LOCAL_TOKEN: str | None = None


def bind_ip_token(remote_ip: str | None, token: str):
    global LAST_LOCAL_TOKEN
    if not token:
        return
    LAST_LOCAL_TOKEN = token
    if remote_ip:
        ACTIVE_IP_TOKENS[remote_ip] = token
        if remote_ip in ("127.0.0.1", "::1", "localhost"):
            ACTIVE_IP_TOKENS["127.0.0.1"] = token
            ACTIVE_IP_TOKENS["::1"] = token
            ACTIVE_IP_TOKENS["localhost"] = token


async def read_json_body(request: web.Request) -> dict[str, Any]:
    if "_cached_json" in request:
        return request["_cached_json"]
    data: dict[str, Any] = {}
    try:
        raw = request.get("_raw_body")
        if raw is None and request.body_exists:
            raw = await request.read()
            request["_raw_body"] = raw
        if raw:
            parsed = json.loads(raw.decode("utf-8", errors="replace"))
            if isinstance(parsed, dict):
                data = dict(parsed)
                # `game.dll` wraps CAMM/CASA/CACUGS/CAPROFILE POST bodies in `{"headers": {...}, "request": {...}}`.
                # Promote `request` keys to top-level (preserving `headers` & `request`) so all handlers see them seamlessly!
                req_inner = parsed.get("request")
                if isinstance(req_inner, dict):
                    for rk, rv in req_inner.items():
                        if rk not in ("headers", "request") and rk not in data:
                            data[rk] = rv
    except Exception:
        pass
    request["_cached_json"] = data
    return data


def resolve_request_user(request: web.Request, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Resolves the exact player account for an incoming HTTP request:
      1. `Authorization: Bearer <token>` or `X-Auth-Token` header
      2. JSON body (`headers.key`, `key`, `netease_token`, `token`, `twas_token`, `access_token`, `steam_ticket`)
      3. Query parameter `?token=...`
      4. Explicit `user_id` (`headers.user_id` or `body.user_id`)
      5. IP session binding (`ACTIVE_IP_TOKENS[request.remote]`)
      6. Default starter account (`10001`) if local singleplayer bootstrap
    """
    body = body or {}
    headers_obj = body.get("headers") if isinstance(body.get("headers"), dict) else {}

    candidates = [
        request.headers.get("Authorization"),
        request.headers.get("X-Auth-Token"),
        headers_obj.get("key"),
        body.get("key"),
        body.get("netease_token"),
        body.get("token"),
        body.get("twas_token"),
        body.get("access_token"),
        body.get("steam_ticket"),
        body.get("wg_auth_token"),
        request.query.get("token"),
    ]

    for cand in candidates:
        if cand and str(cand).strip() not in ("", "dummy", "none", "null"):
            resolved = db.resolve_token(str(cand))
            if resolved:
                return resolved

    uid_cand = headers_obj.get("user_id") or body.get("user_id") or request.query.get("user_id")
    if uid_cand and str(uid_cand).isdigit():
        acc = db.get_account_by_id(int(uid_cand))
        if acc:
            return {
                "user_id": int(acc["user_id"]),
                "username": acc["username"],
                "display_name": acc["display_name"],
                "token": f"twa_{acc['user_id']}_session",
                "refresh_token": f"ref_{acc['user_id']}_session",
            }

    remote = request.remote or ""
    ip_tok = ACTIVE_IP_TOKENS.get(remote)
    if ip_tok:
        resolved = db.resolve_token(ip_tok)
        if resolved:
            return resolved

    if remote in ("127.0.0.1", "::1", "localhost") and LAST_LOCAL_TOKEN:
        resolved = db.resolve_token(LAST_LOCAL_TOKEN)
        if resolved:
            return resolved

    # Ensure at least default account 10001 exists
    fallback = db.resolve_token("token_local_arena_10001")
    if fallback:
        return fallback

    return {
        "user_id": 10001,
        "username": "Commander",
        "display_name": "Commander",
        "token": "twa_10001_default",
        "refresh_token": "ref_10001_default",
    }


# ------------------------------------------------------------------
# Server Access Password Check (Open vs Password-Protected Server)
# ------------------------------------------------------------------
def check_server_password(
    request: web.Request,
    body: dict[str, Any] | None = None,
    *,
    reset_on_success: bool = False,
) -> web.Response | None:
    """
    If `server_password` is configured (non-empty) in `server_config.json`, enforces that
    the caller provides the matching password via `X-Server-Password` header or JSON `server_password`.
    Protected by progressive IP anti-bruteforce (`server/security.py`).
    """
    cfg = load_server_config()
    expected = str(cfg.get("server_password") or "")
    if not expected:
        return None
    rl_err = check_ip_rate_limit(request)
    if rl_err is not None:
        return rl_err
    supplied = (request.headers.get("X-Server-Password") or "").strip()
    if not supplied and isinstance(body, dict):
        supplied = str(body.get("server_password") or "").strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        # Count wrong supplied passwords (and empty attempts on verify_password) toward IP bruteforce
        attempts_remaining = None
        if supplied or reset_on_success:
            st = ip_guard.record_failure(get_client_ip(request))
            if st["blocked"]:
                return make_rate_limit_response(st["retry_after"], st["strike_level"])
            attempts_remaining = st["attempts_remaining"]
        payload = {
            "status": "error",
            "error": "server_password_required",
            "password_protected": True,
            "message": "Требуется правильный пароль сервера / Invalid or missing server password.",
        }
        if attempts_remaining is not None:
            payload["attempts_remaining"] = attempts_remaining
        return web.json_response(payload, status=403)
    if reset_on_success:
        ip_guard.record_success(get_client_ip(request))
    return None


async def handle_api_verify_password(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    err = check_server_password(request, body, reset_on_success=True)
    if err is not None:
        return err
    cfg = load_server_config()
    return web.json_response(
        {
            "status": "ok",
            "password_protected": bool(str(cfg.get("server_password") or "")),
        }
    )


# ------------------------------------------------------------------
# SA-MP Launcher REST Endpoints (Auth & Server Browser Info)
# ------------------------------------------------------------------
async def handle_api_register(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    pw_err = check_server_password(request, body, reset_on_success=False)
    if pw_err is not None:
        return pw_err
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "").strip()
    try:
        res = db.register_account(username, password)
        ip_guard.record_success(get_client_ip(request))
        bind_ip_token(request.remote, res["session_token"])
        uid_int = int(res["user_id"])
        from server.plugin_manager import plugin_manager
        plugin_manager.emit_sync("on_player_register", res)
        return web.json_response(
            {
                "status": "ok",
                "user_id": uid_int,
                "username": res["username"],
                "nickname": res["display_name"],
                "auth_token": res["session_token"],
                "session_token": res["session_token"],
                "refresh_token": res["refresh_token"],
                "onboarding_seen": db.get_onboarding_seen(uid_int),
                "vip": db.get_vip_info(uid_int),
                "balances": db.get_player_balances(uid_int),
            }
        )
    except ValueError as ve:
        return web.json_response({"status": "error", "message": str(ve)}, status=400)
    except Exception as e:
        return web.json_response({"status": "error", "message": str(e)}, status=500)


async def handle_api_login(request: web.Request) -> web.Response:
    rl_err = check_ip_rate_limit(request)
    if rl_err is not None:
        return rl_err
    body = await read_json_body(request)
    pw_err = check_server_password(request, body, reset_on_success=False)
    if pw_err is not None:
        return pw_err
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "").strip()
    client_ip = get_client_ip(request)
    try:
        res = db.login_account(username, password)
        ip_guard.record_success(client_ip)
        bind_ip_token(request.remote, res["session_token"])
        uid_int = int(res["user_id"])
        from server.plugin_manager import plugin_manager
        plugin_manager.emit_sync("on_player_login", res)
        return web.json_response(
            {
                "status": "ok",
                "user_id": uid_int,
                "username": res["username"],
                "nickname": res["display_name"],
                "auth_token": res["session_token"],
                "session_token": res["session_token"],
                "refresh_token": res["refresh_token"],
                "onboarding_seen": db.get_onboarding_seen(uid_int),
                "vip": db.get_vip_info(uid_int),
                "balances": db.get_player_balances(uid_int),
            }
        )
    except ValueError as ve:
        st = ip_guard.record_failure(client_ip)
        if st["blocked"]:
            return make_rate_limit_response(st["retry_after"], st["strike_level"])
        return web.json_response(
            {
                "status": "error",
                "message": str(ve),
                "attempts_remaining": st["attempts_remaining"],
            },
            status=401,
        )
    except Exception as e:
        return web.json_response({"status": "error", "message": str(e)}, status=500)


async def handle_api_account_me(request: web.Request) -> web.Response:
    tok = (
        request.headers.get("X-Session-Token")
        or request.headers.get("Authorization")
        or request.query.get("token")
        or ""
    )
    resolved = db.resolve_token(str(tok)) if tok else None
    if not resolved:
        return web.json_response({"status": "error", "message": "Invalid session token"}, status=401)
    uid_int = int(resolved["user_id"])
    return web.json_response(
        {
            "status": "ok",
            "user_id": uid_int,
            "username": resolved["username"],
            "nickname": resolved["display_name"],
            "onboarding_seen": db.get_onboarding_seen(uid_int),
            "vip": db.get_vip_info(uid_int),
            "balances": db.get_player_balances(uid_int),
        }
    )


async def handle_api_set_active_player(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    pw_err = check_server_password(request, body)
    if pw_err is not None:
        return pw_err
    token = str(body.get("token") or body.get("auth_token") or "").strip()
    resolved = db.resolve_token(token) if token else None
    if not resolved:
        return web.json_response({"status": "error", "message": "Invalid session token"}, status=401)
    bind_ip_token(request.remote, resolved["token"])
    uid_int = int(resolved["user_id"])
    # Optional Launcher-supplied battle mode & multi-map preferences
    pref_modes = body.get("preferred_modes") if isinstance(body.get("preferred_modes"), list) else None
    pref_maps = body.get("preferred_maps") if "preferred_maps" in body else None
    pref_mask = body.get("preferred_mask") if "preferred_mask" in body else None
    pref_map = body.get("preferred_map") if "preferred_map" in body else None
    if pref_modes is not None or pref_maps is not None or pref_mask is not None or pref_map is not None:
        match_prefs = db.set_match_prefs(
            uid_int,
            modes=[str(m) for m in pref_modes] if pref_modes is not None else None,
            preferred_maps=pref_maps,
            preferred_mask=pref_mask,
            preferred_map=str(pref_map) if pref_map is not None else None,
        )
    else:
        match_prefs = db.get_match_prefs(uid_int)
    return web.json_response(
        {
            "status": "ok",
            "onboarding_seen": db.get_onboarding_seen(uid_int),
            "vip": db.get_vip_info(uid_int),
            "match_prefs": match_prefs,
            "active_player": {
                "user_id": uid_int,
                "username": resolved["username"],
                "nickname": resolved["display_name"],
            },
        }
    )


async def handle_api_match_prefs(request: web.Request) -> web.Response:
    """
    `GET/POST /api/player/match_prefs` — reads or updates a player's battle mode
    (`modes`: subset of `["territory", "annihilation"]`) and multi-map filter
    (`maps`: list of map keys, or `mask`: 4-hex bitmask, or legacy `map`: single key / `"random"`).
    Also live-updates any active matchmaking ticket for this player!
    """
    body = await read_json_body(request) if request.method == "POST" else {}
    tok = (
        request.headers.get("X-Session-Token")
        or request.headers.get("Authorization")
        or body.get("token")
        or request.query.get("token")
        or ""
    )
    resolved = db.resolve_token(str(tok)) if tok else None
    if not resolved:
        resolved = resolve_request_user(request, body)
    uid_int = int(resolved["user_id"])
    if request.method == "POST":
        modes_in = body.get("modes") if isinstance(body.get("modes"), list) else None
        maps_in = body.get("maps") if "maps" in body else body.get("preferred_maps")
        mask_in = body.get("mask") if "mask" in body else body.get("preferred_mask")
        map_in = body.get("map") if "map" in body else body.get("preferred_map")
        prefs = db.set_match_prefs(
            uid_int,
            modes=[str(m) for m in modes_in] if modes_in is not None else None,
            preferred_maps=maps_in,
            preferred_mask=mask_in,
            preferred_map=str(map_in) if map_in is not None else None,
        )
        mm = request.app.get("matchmaker")
        if mm and hasattr(mm, "update_user_ticket_prefs"):
            mm.update_user_ticket_prefs(str(uid_int), prefs["modes"], prefs["maps"])
    else:
        prefs = db.get_match_prefs(uid_int)
    return web.json_response(
        {
            "status": "ok",
            "user_id": uid_int,
            "modes": prefs["modes"],
            "maps": prefs["maps"],
            "all_maps": prefs["all_maps"],
            "mask": prefs["mask"],
            "map": prefs["map"],
            "allowed_modes": get_allowed_battle_modes(),
            "enabled_mask": mask_to_hex(get_enabled_base_mask()),
            "available_maps": get_public_maps_payload(),
        }
    )


def _collect_live_counts(request: web.Request) -> dict[str, Any]:
    xmpp = request.app.get("xmpp")
    relay = request.app.get("relay")
    matchmaker = request.app.get("matchmaker")

    online_ids = xmpp.online_user_ids() if xmpp else set()
    online_count = len(online_ids)
    queue_stats = matchmaker.get_queue_counts() if matchmaker else {"players": 0, "territory": 0, "annihilation": 0}
    active_battles = relay.active_battles_list() if relay else []

    with db._connect() as conn:
        acc_count = int(conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"])

    return {
        "online_players": online_count,
        "queue": queue_stats,
        "active_battles": active_battles,
        "registered_accounts": acc_count,
    }


async def handle_api_server_info(request: web.Request) -> web.Response:
    cfg = load_server_config()
    counts = _collect_live_counts(request)
    meta = get_catalog_meta()
    factions = sorted({c["faction"] for c in meta.get("commanders", {}).values()})
    mods = list_server_mods()
    beacon = request.app.get("beacon")
    pw_protected = bool(str(cfg.get("server_password") or ""))
    from server.updater import SERVER_VERSION

    return web.json_response(
        {
            "status": "ok",
            "name": cfg.get("server_name", "Total War: Arena — Open Dedicated Server"),
            "motd": cfg.get("motd", "PvP, Co-op vs AI, Parties & Custom Battles"),
            "version": "35732",
            "server_version": f"v{SERVER_VERSION}",
            "region": cfg.get("region", "global"),
            "mode": "PvP / PvE / Custom",
            "password_protected": pw_protected,
            "beacon_enabled": bool(cfg.get("beacon_enabled", True)),
            "beacon_marker": str(cfg.get("beacon_marker") or "twamp-server-beacon-v1"),
            "beacon": beacon.get_status() if beacon else None,
            "online_players": counts["online_players"],
            "queued_players": counts["queue"]["players"],
            "active_battles": len(counts["active_battles"]),
            "max_players": 200,
            "registered_accounts": counts["registered_accounts"],
            "factions": factions,
            "battle_modes": get_allowed_battle_modes(),
            "enabled_maps_mask": mask_to_hex(get_enabled_base_mask()),
            "maps": get_public_maps_payload(),
            "vip_multiplier": float(cfg.get("vip_reward_multiplier", 1.5)),
            "external_checkout_url": str((cfg.get("monetization") or {}).get("external_checkout_url") or ""),
            "mods_count": len(mods),
            "mods": [{"filename": m["filename"], "size": m["size"], "version": m["version"]} for m in mods],
            "ports": {
                "http": int(cfg.get("http_port", 8000)),
                "xmpp": int(cfg.get("xmpp_port", 5222)),
                "ping_udp": int(getattr(request.app.get("relay"), "udp_port", cfg.get("ping_udp_port", 55563))),
                "relay_tcp": int(getattr(request.app.get("relay"), "tcp_port", cfg.get("relay_tcp_port", 55564))),
                "voice_udp": int(getattr(request.app.get("voice"), "udp_port", cfg.get("voice_udp_port", 55565))),
                "lan_beacon_udp": int(getattr(beacon, "lan_port", cfg.get("lan_beacon_port", 55566))),
            },
        }
    )


async def handle_twa_mod_status(request: web.Request) -> web.Response:
    """
    `GET /api/status` polled by `twa_mod.dll` (`twa_status()` in `twa_mod.lua`).
    Must use compact JSON formatting so `twa_mod.lua`'s Lua pattern matching
    (`"mode":"territory"`, `"queue":(%b{})`, `"online":(%d+)`) matches cleanly!
    """
    counts = _collect_live_counts(request)
    battles_out = []
    for b in counts["active_battles"]:
        m_type = "territory" if "territory" in str(b.get("map_name", "")).lower() else "annihilation"
        battles_out.append(
            {
                "id": b["battle_id"],
                "map": b["map_name"],
                "mode": m_type,
                "players": b["players"],
            }
        )

    payload = {
        "online": max(1, counts["online_players"]) if counts["online_players"] else 0,
        "at": int(time.time()),
        "queue": {
            "players": counts["queue"]["players"],
            "modes": {
                "territory": counts["queue"]["territory"],
                "annihilation": counts["queue"]["annihilation"],
            },
            "allowed": get_allowed_battle_modes(),
        },
        "maps": list(ALL_BASE_KEYS),
        "enabled_mask": mask_to_hex(get_enabled_base_mask()),
        "battles": battles_out,
    }
    return web.Response(
        text=json.dumps(payload, separators=(",", ":")),
        content_type="application/json",
    )


async def handle_queue_modes_rpc(request: web.Request) -> web.Response:
    """
    `POST /v2/rpc/queue_modes?unwrap` called by `twa_mod.dll`.
    CRITICAL (`0x10001b5b` in `twa_mod.dll`): the response body MUST begin with `{"modes"`
    and fit within 255 bytes! Uses a compact 4-hex bitmask (`"mask":"ffff"`) for all 16 maps
    (~68 bytes total — 3.7x smaller than the 255-byte limit!).
    """
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])

    modes_in = [str(m) for m in body["modes"]] if isinstance(body.get("modes"), list) else None
    mask_in = body.get("mask") if "mask" in body else None
    maps_in = body.get("maps") if isinstance(body.get("maps"), list) else None
    map_in = str(body["map"]) if isinstance(body.get("map"), str) else None
    if modes_in is not None or mask_in is not None or maps_in is not None or map_in is not None:
        prefs = db.set_match_prefs(
            uid,
            modes=modes_in,
            preferred_mask=mask_in,
            preferred_maps=maps_in,
            preferred_map=map_in,
        )
        mm = request.app.get("matchmaker")
        if mm and hasattr(mm, "update_user_ticket_prefs"):
            mm.update_user_ticket_prefs(str(uid), prefs["modes"], prefs["maps"])
    else:
        prefs = db.get_match_prefs(uid)

    compact = json.dumps(
        {"modes": prefs["modes"], "mask": prefs["mask"], "map": prefs["map"]},
        separators=(",", ":"),
    )
    return web.Response(text=compact, content_type="application/json")


# ------------------------------------------------------------------
# Game Client Auth Endpoints (`CAUSER` / `CASAG` / `CATNC`)
# ------------------------------------------------------------------
def _build_client_auth_payload(request: web.Request, user: dict[str, Any]) -> dict[str, Any]:
    cfg = load_server_config()
    host, port = resolve_public_host(request.headers.get("Host"))
    xmpp_port = int(cfg.get("xmpp_port", 5222))

    uid = str(user["user_id"])
    nick = str(user.get("display_name") or user.get("username") or f"Commander{uid}")
    token = str(user.get("token") or f"twa_{uid}_session")
    refresh = str(user.get("refresh_token") or f"ref_{uid}_session")

    data = {
        "status": "success",
        "result": "ok",
        "backend": "neteasegov",
        "backend_access_token": token,
        "backend_user_id": uid,
        "user_id": uid,
        "nick": nick,
        "nickname": nick,
        "display_name": nick,
        "twas_token": token,
        "twas_user_id": uid,
        "key": token,
        "access_token": token,
        "refresh_token": refresh,
        "expires_at_access": int(time.time()) + 86400 * 30,
        "casag_url": f"http://{host}:{port}",
        "wg_id": uid,
        "wg_auth_token": token,
        "wg_remember_me": token,
        "region": str(cfg.get("region", "global")),
        # XMPP credentials (`0x10c23c80` / `/refresh_xmpp`)
        "jid": f"{uid}@{host}",
        "xmpp_jid": f"{uid}@{host}",
        "xmpp_user": uid,
        "password": token,
        "xmpp_password": token,
        "xmpp_token": token,
        "xmpp_host": host,
        "host": host,
        "xmpp_port": xmpp_port,
        "port": xmpp_port,
        "muc_domain": f"conference.{host}",
        "aws_access_key_id": "local_key",
        "aws_secret_access_key": "local_secret",
        "aws_security_token": "local_token",
    }
    resp = dict(data)
    resp["headers"] = {"status": "success", "request_version": 1}
    resp["response"] = data
    return resp


async def handle_game_auth(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid_int = int(user["user_id"])
    ban = db.check_ban_status(uid_int)
    if ban["is_banned"]:
        return web.json_response(
            {
                "status": "error",
                "result": "banned",
                "error": "account_banned",
                "message": f"Аккаунт заблокирован: {ban['ban_reason']}",
                "ban_until": ban["ban_until"],
            },
            status=403,
        )
    bind_ip_token(request.remote, user["token"])
    return web.json_response(_build_client_auth_payload(request, user))


async def handle_netease_id_lookup(request: web.Request) -> web.Response:
    """
    Translates a platform/voice user ID (`GET /local-usermap.<host>/neteaseid/<uid>` or `/neteaseid/<uid>`)
    into an Arena `ca` user ID.
    CRITICAL (`game.dll @ 0x10bf57cc`): `F2pServerInterface` parses the raw response with
    `sscanf(body, "{\"ca\":\"%[^\"]\"}", out)` — compact JSON with NO spaces and key `"ca"` first!
    """
    uid_str = str(request.match_info.get("uid") or "10001").strip()
    acc = db.get_account_by_id(uid_str)
    uid_int = int(acc["user_id"]) if acc else (int(uid_str) if uid_str.isdigit() else 10001)
    compact = json.dumps({"ca": str(uid_int)}, separators=(",", ":"))
    return web.Response(text=compact, content_type="application/json")


async def handle_tnc(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    return web.json_response(
        {
            "status": "success",
            "result": "ok",
            "user_id": uid,
            "document_id": "1",
            "source": "twa",
            "accepted": True,
            "terms_accepted": True,
            "request": {"user_id": uid, "document_id": "1"},
        }
    )

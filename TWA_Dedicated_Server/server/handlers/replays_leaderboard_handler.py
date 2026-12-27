"""
Replays (`SSReplayManager`), Leaderboards (`CALB`), Promos & Reports Handler
(`server/handlers/replays_leaderboard_handler.py`)

Eliminates unhandled `[FALLBACK]` requests for:
  - `/replay_header`, `/list_replays`, `/list_replays/live`, `/set_favourite`,
    `/request_chunk_range`, `/viewer_ping`
  - `/top_players`, `/player_percentile`
  - `/redeem`, `/redeem-entitlement`, `/wargaming_offer`, `/report`
"""

import logging
import time
from aiohttp import web

from server.db.database import db
from server.handlers.auth_handler import read_json_body, resolve_request_user

logger = logging.getLogger("twa.replays")


async def handle_replay_header(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])

    battle_id = str(body.get("battle_id") or int(time.time()))
    header_obj = body.get("header")
    if not isinstance(header_obj, dict):
        header_obj = {"raw": str(header_obj or ""), "battle_id": battle_id}

    db.save_replay_header(uid, battle_id, header_obj)
    logger.info(f"[REPLAY] Saved replay header uid={uid} battle_id={battle_id}")
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "battle_id": battle_id,
            "user_id": str(uid),
        }
    )


async def handle_list_replays(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])

    favs_only = bool(body.get("favourites", False))
    replays = db.list_replays(uid, favourites_only=favs_only)
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "replays": replays,
            "continue_from": "",
        }
    )


async def handle_set_favourite(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])

    battle_id = str(body.get("battle_id") or "")
    fav = bool(body.get("set", body.get("favourite", True)))
    if battle_id:
        db.set_replay_favourite(uid, battle_id, fav)
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "battle_id": battle_id,
            "favourite": fav,
        }
    )


async def handle_replay_stream_stub(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "result": "ok", "chunks": []})


async def handle_top_players(request: web.Request) -> web.Response:
    players = db.get_top_players(limit=50)
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "top_players": players,
        }
    )


async def handle_player_percentile(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])
    pct = db.get_player_percentile(uid)
    return web.json_response({"status": "ok", "result": "ok", **pct})


async def handle_promo_or_report(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])

    # Support promo code redemption directly via in-game `/redeem` or `/redeem-entitlement`
    code = str(body.get("code") or body.get("promo_code") or body.get("voucher") or body.get("entitlement_code") or "").strip()
    redeemed_info = None
    if code and ("redeem" in request.path):
        try:
            redeemed_info = db.redeem_promo_code(uid, code)
            logger.info(f"[PROMO] uid={uid} redeemed code={code} -> {redeemed_info['granted']}")
        except ValueError as ex:
            return web.json_response({"status": "error", "result": "error", "message": str(ex)}, status=400)

    prof = db.get_full_profile(uid)
    resp = {
        "status": "ok",
        "result": "ok",
        "user_id": str(uid),
        "saved": prof["saved"],
        "events": [],
        "properties": prof["properties"],
        "offers": [],
        "entitlements": [],
    }
    if redeemed_info is not None:
        resp["redeemed"] = redeemed_info
    return web.json_response(resp)

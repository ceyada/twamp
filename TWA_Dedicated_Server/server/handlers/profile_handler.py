"""
Profile, Hangar Progression (`/profile/`, `/event/`, `/property`), Missions,
Tutorial Progress & Friends Handler (`server/handlers/profile_handler.py`)

CRITICAL BINARY CONTRACT (`0x10bff100..0x10bff7b8`):
  - `/event/` and `/property` MUST return `"result": "ok"` (NOT `"ok_resync"`)!
    Returning `"ok_resync"` calls `0x10bd8540` -> `0x10bc5d60`, freeing every `F2pUnit*`
    in `F2pProfile` while Hangar UI panels still hold cached pointers (causing the
    Use-After-Free crash at `game.dll+0xd74038` when switching to Tier 2/3!).
  - Under `"result": "ok"`, `game.dll` applies `"events"` incrementally in place
    (`0x10bff3f0..0x10bff772`) and refreshes `"properties"` (`0x10bd8940`) without
    invalidating any cached `F2pUnit*` pointers!
"""

import logging
import time
from aiohttp import web

from server.config import load_server_config
from server.db.database import db
from server.handlers.auth_handler import read_json_body, resolve_request_user
from server.handlers.casa_handler import handle_casa_event, is_casa_event_request

logger = logging.getLogger("twa.profile")


def _extract_profile_property_updates(body: dict) -> dict:
    """
    `game.dll` sends `active_commander` and `active_title` inside the JSON request body
    of `/profile/` (`0x10bce000`), `/event/` (`0x10bce0f0`), AND `/tutorial-progress/` (`0x10bce580`)!
    """
    updates: dict = {}
    req_inner = body.get("request") if isinstance(body.get("request"), dict) else {}
    for src in (body, req_inner):
        if not isinstance(src, dict):
            continue
        for key in ("active_commander", "active_title", "active_scene", "active_portrait"):
            val = src.get(key)
            if val is not None and str(val).strip() not in ("", "0"):
                updates[key] = val
    return updates


async def handle_profile(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])

    # CRITICAL (`0x10bce000`): Client persists selected commander (`active_commander`) &
    # selected profile portrait/title (`active_title`) by sending them in `POST /profile/`!
    prop_updates = _extract_profile_property_updates(body)
    if prop_updates:
        logger.info(f"[PROFILE UPDATE] uid={uid} updates={prop_updates}")
        db.update_properties(uid, prop_updates)

    prof = db.get_full_profile(uid)
    # Mark first login seen without altering `saved` so subsequent launches skip repeat welcome dialogs!
    if not db.get_onboarding_seen(uid):
        with db._connect() as conn:
            conn.execute("UPDATE profiles SET onboarding_seen = 1 WHERE user_id = ? AND onboarding_seen = 0", (uid,))
    resp = dict(prof)
    resp["profile"] = prof
    resp["timestamp"] = int(time.time() * 1000)
    resp["status"] = "ok"
    resp["result"] = "ok"
    return web.json_response(resp)


async def handle_event_dispatch(request: web.Request) -> web.Response:
    """
    Routes `/event` and `/event/`:
      - If CASA battle arbitration event (`battle_key` / `seq_id` / `type: results`),
        dispatches to `handle_casa_event`.
      - Otherwise processes CAPROFILE Purchase Option / loadout events via `db.apply_events`
        and returns `"result": "ok"` with exact topological incremental `"events"` deltas!
    """
    body = await read_json_body(request)
    if is_casa_event_request(request, body):
        return await handle_casa_event(request, body)

    user = resolve_request_user(request, body)
    uid = int(user["user_id"])

    events = body.get("events")
    if not isinstance(events, list):
        req_inner = body.get("request")
        if isinstance(req_inner, dict) and isinstance(req_inner.get("events"), list):
            events = req_inner["events"]
        elif body.get("purchase_option") or body.get("po"):
            events = [body]
        else:
            events = []

    prop_updates = _extract_profile_property_updates(body)
    if prop_updates:
        db.update_properties(uid, prop_updates)

    logger.info(f"[EVENT] uid={uid} count={len(events)} props={prop_updates} events={events}")
    delta = db.apply_events(uid, events)
    try:
        from server.plugin_manager import plugin_manager
        plugin_manager.emit_sync("on_event_after", uid, events, delta)
    except Exception:
        pass
    prof = db.get_full_profile(uid)
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "timestamp": int(time.time() * 1000),
            "user_id": str(uid),
            "saved": prof["saved"],
            "events": delta.get("events", []),
            "properties": prof["properties"],
            "profile_records": delta["profile_records"],
            "tokens": delta["tokens"],
            "active_boosters": delta["active_boosters"],
        }
    )


async def handle_property(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])

    updates = {}
    req_obj = body.get("request") if isinstance(body.get("request"), dict) else {}
    # Exact schema from `game.dll @ 0x10bce880`: `{"property_id": "...", "property_value": "..."}`
    for src in (body, req_obj):
        if not isinstance(src, dict):
            continue
        if "property_id" in src and "property_value" in src:
            updates[str(src["property_id"])] = src["property_value"]
        elif isinstance(src.get("properties"), dict):
            updates.update(src["properties"])
        elif "property" in src and "value" in src:
            updates[str(src["property"])] = src["value"]
        elif "key" in src and "value" in src:
            updates[str(src["key"])] = src["value"]
    if not updates:
        for k, v in (req_obj or body).items():
            if k not in ("headers", "user_id", "key", "request", "profile_timestamp", "appid"):
                updates[k] = v

    logger.info(f"[PROPERTY] uid={uid} updates={updates}")
    if updates:
        db.update_properties(uid, updates)
    prof = db.get_full_profile(uid)
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "timestamp": int(time.time() * 1000),
            "user_id": str(uid),
            "saved": prof["saved"],
            "events": [],
            "properties": prof["properties"],
        }
    )


async def handle_missions(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])
    path = request.path.lower()
    req_obj = body.get("request") if isinstance(body.get("request"), dict) else {}
    mkey = str(
        body.get("mission_key")
        or req_obj.get("mission_key")
        or body.get("key")
        or req_obj.get("key")
        or ""
    ).strip()

    if "claim" in path and mkey:
        state = db.claim_mission_reward(uid, mkey)
        xmpp = request.app.get("xmpp")
        if xmpp:
            await xmpp.push_subject_notification(
                str(uid),
                sender="caprofile.xmpp.twa",
                subject="profile_updated",
                body="",
            )
    elif ("reroll" in path or "cancel" in path) and mkey:
        state = db.reroll_or_cancel_mission(uid, mkey)
    else:
        state = db.get_missions_state(uid)
    return web.json_response(state)


async def handle_tutorial_progress(request: web.Request) -> web.Response:
    """
    `POST /tutorial-progress/` (`0x10bd41a0` -> `0x10bce5c2`):
    Persists `tutorial_progress` level & `onboarding_seen = 1` in SQLite and returns
    `result: "ok"` + `saved` + `events: []` + `properties` so the client updates in place
    without triggering a redundant `/profile/` reload!
    """
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])

    raw_lvl = body.get("tutorial_progress", body.get("progress", 4))
    try:
        tut_lvl = max(4, int(raw_lvl))
    except (TypeError, ValueError):
        tut_lvl = 4

    prop_updates = _extract_profile_property_updates(body)
    if prop_updates:
        db.update_properties(uid, prop_updates)
    prof = db.mark_onboarding_seen(uid, tutorial_level=tut_lvl)
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "timestamp": int(time.time() * 1000),
            "user_id": str(uid),
            "saved": prof["saved"],
            "events": [],
            "properties": prof["properties"],
            "tutorial_completed": True,
            "progress": tut_lvl,
        }
    )


async def handle_news(request: web.Request) -> web.Response:
    cfg = load_server_config()
    rows = db.list_server_news()
    if rows:
        news_items = [
            {
                "id": str(r["id"]),
                "title": r["title"],
                "content": r["content"],
                "timestamp": int(r["created_at"]),
                "url": r.get("url") or "",
            }
            for r in rows
        ]
    else:
        news_items = [
            {
                "id": "1",
                "title": cfg.get("server_name", "Total War: Arena — Open Server"),
                "content": cfg.get("motd", "Welcome Commanders!"),
                "timestamp": int(time.time()),
                "url": "",
            }
        ]
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "news": news_items,
        }
    )


async def handle_friends_action(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])

    target_id = body.get("friend_id") or body.get("target_user_id")
    target_name = body.get("friend_name") or body.get("name") or body.get("username")

    friend_acc = None
    if target_id and str(target_id).isdigit():
        friend_acc = db.get_account_by_id(int(target_id))
    elif target_name:
        friend_acc = db.get_account_by_name(str(target_name))

    if friend_acc:
        fid = int(friend_acc["user_id"])
        if "remove" in request.path or "delete" in request.path:
            db.remove_friend(uid, fid)
        else:
            db.add_friend(uid, fid)

    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "friends": db.get_friends_list(uid),
        }
    )

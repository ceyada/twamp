"""
CASA Battle Arbitration & Post-Battle Results Handler (`server/handlers/casa_handler.py`)

Implements exact `game.dll` CASA client expectations (`0x10bf63c0`, `0x10bf6840`, `0x10bfa550`, `0x10bfa6b0`, `0x10bf8110`):
  - `/enroll` -> `{"result": "ok", "status": "ok"}`
  - `/check` (with `battle_key` / `battle_id`) -> `{"result": "ok", "status": "ok", "all_users_ready": True}`
  - `/event` (with `battle_key` / `seq_id`) -> processes `results` events, awards XP & Silver via
    `db.award_battle_rewards`, and pushes XMPP `battle_results_saved` + `profile_update`!
  - `/battle_results/*` & `/twa-battle-results.local/*` -> returns post-battle scoreboard & rewards JSON.
"""

import logging
import time
from typing import Any
from aiohttp import web

from server.db.database import db
from server.handlers.auth_handler import read_json_body, resolve_request_user

logger = logging.getLogger("twa.casa")

# Bounded in-memory deduplication caches for active battle arbitration (results are stored on disk in SQLite!)
BATTLE_ENROLLMENTS: dict[str, set[str]] = {}
REWARDED_USER_BATTLES: set[tuple[str, str]] = set()
_MAX_ARBITRATION_MEM = 2000


def _trim_arbitration_sets() -> None:
    if len(BATTLE_ENROLLMENTS) > _MAX_ARBITRATION_MEM:
        for k in list(BATTLE_ENROLLMENTS.keys())[: len(BATTLE_ENROLLMENTS) - (_MAX_ARBITRATION_MEM // 2)]:
            BATTLE_ENROLLMENTS.pop(k, None)
    if len(REWARDED_USER_BATTLES) > _MAX_ARBITRATION_MEM:
        REWARDED_USER_BATTLES.clear()


def is_casa_check_request(request: web.Request, body: dict[str, Any]) -> bool:
    headers_obj = body.get("headers") if isinstance(body.get("headers"), dict) else {}
    req_obj = body.get("request") if isinstance(body.get("request"), dict) else {}
    return bool(
        body.get("battle_key")
        or body.get("battle_id")
        or req_obj.get("battle_key")
        or req_obj.get("battle_id")
        or headers_obj.get("battle_key")
        or headers_obj.get("battle_id")
        or request.path.startswith("/casa/")
    )


def is_casa_event_request(request: web.Request, body: dict[str, Any]) -> bool:
    headers_obj = body.get("headers") if isinstance(body.get("headers"), dict) else {}
    req_obj = body.get("request") if isinstance(body.get("request"), dict) else {}
    if (
        body.get("battle_key")
        or req_obj.get("battle_key")
        or headers_obj.get("battle_key")
        or "seq_id" in body
        or "seq_id" in req_obj
    ):
        return True
    events = body.get("events") or req_obj.get("events")
    if isinstance(events, list) and events:
        first = events[0]
        if isinstance(first, dict) and ("type" in first and "purchase_option" not in first):
            return True
    return request.path.startswith("/casa/")


async def handle_casa_enroll(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    headers_obj = body.get("headers") if isinstance(body.get("headers"), dict) else {}
    bkey = str(body.get("battle_key") or headers_obj.get("battle_key") or body.get("battle_id") or "default_battle")
    logger.info(f"[CASA ENROLL] uid={uid} bkey={bkey} keys={list(body.keys())}")

    BATTLE_ENROLLMENTS.setdefault(bkey, set()).add(uid)
    _trim_arbitration_sets()
    return web.json_response({"result": "ok", "status": "ok"})


async def handle_casa_check(request: web.Request, body: dict[str, Any] | None = None) -> web.Response:
    if body is None:
        body = await read_json_body(request)
    logger.info(f"[CASA CHECK] keys={list(body.keys())} battle_key={body.get('battle_key')} battle_id={body.get('battle_id')}")
    return web.json_response(
        {
            "result": "ok",
            "status": "ok",
            "all_users_ready": True,
        }
    )


async def handle_casa_event(request: web.Request, body: dict[str, Any] | None = None) -> web.Response:
    if body is None:
        body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = int(user["user_id"])
    uid_str = str(uid)

    headers_obj = body.get("headers") if isinstance(body.get("headers"), dict) else {}
    bkey = str(body.get("battle_key") or headers_obj.get("battle_key") or f"battle_{int(time.time())}")

    events = body.get("events") if isinstance(body.get("events"), list) else []
    has_results = False
    won = True
    victory_mean = "elimination"
    duration_sec = 300
    kills = 0
    damage = 0
    score = 0
    raw_results_payload: Any = {}

    def _safe_int(val: Any) -> int:
        try:
            return int(float(val))
        except (TypeError, ValueError):
            return 0

    for ev in events:
        if not isinstance(ev, dict):
            continue
        ev_type = str(ev.get("type") or "").lower()
        if ev_type in ("results", "battle_results", "end", "finish", "game_over"):
            has_results = True
            raw_results_payload = ev.get("data") or ev.get("results") or ev
            if isinstance(raw_results_payload, dict):
                if "won" in raw_results_payload:
                    won = bool(raw_results_payload["won"])
                elif "result" in raw_results_payload:
                    won = str(raw_results_payload["result"]).lower() in ("win", "victory", "1", "true")
                victory_mean = str(raw_results_payload.get("victory_mean", victory_mean))
                duration_sec = _safe_int(raw_results_payload.get("duration", duration_sec)) or duration_sec
                kills = max(kills, _safe_int(raw_results_payload.get("kills") or raw_results_payload.get("kills_made") or 0))
                damage = max(damage, _safe_int(raw_results_payload.get("damage") or raw_results_payload.get("damage_dealt") or 0))
                score = max(score, _safe_int(raw_results_payload.get("score") or raw_results_payload.get("total_points") or 0))
                # Also check per-player entry inside `players` list/dict if present
                players_node = raw_results_payload.get("players")
                p_iter = players_node.values() if isinstance(players_node, dict) else (players_node if isinstance(players_node, list) else [])
                for pentry in p_iter:
                    if not isinstance(pentry, dict):
                        continue
                    p_uid = str(pentry.get("user_id") or pentry.get("uid") or pentry.get("id") or "")
                    if p_uid == uid_str:
                        kills = max(kills, _safe_int(pentry.get("kills") or pentry.get("kills_made") or 0))
                        damage = max(damage, _safe_int(pentry.get("damage") or pentry.get("damage_dealt") or 0))
                        score = max(score, _safe_int(pentry.get("score") or pentry.get("total_points") or 0))

    if has_results and (bkey, uid_str) not in REWARDED_USER_BATTLES:
        REWARDED_USER_BATTLES.add((bkey, uid_str))
        squad = db.get_commander_squad_summary(uid)
        rewards = db.award_battle_rewards(
            uid,
            won=won,
            commander_key=squad["commander_key"],
            kills=kills,
            score=score,
            damage=damage,
        )
        try:
            from server.plugin_manager import plugin_manager
            extra = plugin_manager.emit_battle_reward(
                uid,
                {"battle_key": bkey, "won": won, "duration": duration_sec, "commander_key": squad["commander_key"]},
                rewards,
            )
            if extra:
                rewards["plugin_bonus"] = extra
        except Exception:
            pass

        relay = request.app.get("relay")
        room = relay.rooms_by_key.get(bkey) if relay else None
        map_key = room.map_name if room else "salernum_territory"

        result_doc = {
            "status": "ok",
            "result": "victory" if won else "defeat",
            "battle_key": bkey,
            "battle_id": str(room.battle_id if room else 1001),
            "user_id": uid_str,
            "duration": duration_sec,
            "victory_mean": victory_mean,
            "battle_map_key": map_key,
            "character_key": squad["commander_key"],
            "rewards": rewards,
            "ranked_rewards": [],
            "results": raw_results_payload if isinstance(raw_results_payload, (dict, list)) else {},
        }
        db.save_battle_result(bkey, uid, result_doc, battle_id=result_doc["battle_id"])
        _trim_arbitration_sets()

        # Notify client over XMPP (`twa_notifications`) using verified service JIDs (`0x10c2a443` & `0x10c2a4ca`)!
        xmpp = request.app.get("xmpp")
        if xmpp:
            await xmpp.push_subject_notification(
                uid_str,
                sender="casa.xmpp.twa",
                subject="battle_results_saved",
                body=f'{{"battle_key":"{bkey}","battle_id":"{result_doc["battle_id"]}"}}',
            )
            await xmpp.push_subject_notification(
                uid_str,
                sender="caprofile.xmpp.twa",
                subject="profile_updated",
                body="",
            )

    return web.json_response({"result": "ok", "status": "ok"})


async def handle_battle_results(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid_str = str(user["user_id"])

    # Extract battle_key from path or body
    parts = [p for p in request.path.split("/") if p]
    bkey = body.get("battle_key") or (parts[-1].replace(".json", "") if parts else "")

    doc = db.get_battle_result(str(bkey), user_id=int(uid_str) if uid_str.isdigit() else None)
    if not doc:
        squad = db.get_commander_squad_summary(int(uid_str))
        doc = {
            "status": "ok",
            "result": "victory",
            "battle_key": str(bkey or "battle_1001"),
            "battle_id": "1001",
            "user_id": uid_str,
            "duration": 300,
            "victory_mean": "elimination",
            "battle_map_key": "salernum_territory",
            "character_key": squad["commander_key"],
            "rewards": {
                "silver_cents": 150000,
                "unit_xp_cents": 45000,
                "commander_xp_cents": 35000,
                "free_xp_cents": 12000,
            },
            "ranked_rewards": [],
            "results": {},
        }

    return web.json_response(doc)

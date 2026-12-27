"""
CACUGS Custom Battles / Private Lobby Handler (`server/handlers/custom_battle_handler.py`)

Verified binary schemas (`0x10b35710`..`0x10b36260`, `0x10b39f00`..`0x10b3a8f6`, `0x10b68d19`..`0x10b6a500`):
  - Endpoints: `/create`, `/get_games`, `/join`, `/leave`, `/destroy`, `/change_team`,
    `/change_squad`, `/change_game_settings`, `/invite`, `/kick_player`, `/ready`,
    `/unready`, `/start_game`, `/battle_check`.
  - Lobby object (`result` of `/create` & `/join`, array elements in `/get_games`):
    * `game_id`: string
    * `owner_id`: string
    * `settings`: `{"title": str, "length": int, "map": str, "max_players": int, "privacy": "public"|"private", "status": str}`
    * `maps`: `list[str]`
    * `relay_server`: `"<host>:55564"`
    * `battle_key`: string
    * `teams`: `[{"team_id": 0, "team_name": "Team 1"}, {"team_id": 1, "team_name": "Team 2"}]`
    * `players`: `list[player_obj]` with `full_squad_setup` as a DIRECT JSON ARRAY `[[parent, item, id, qty], ...]`!
  - XMPP notifications (`from="cacugs.xmpp.twa"`, XML child elements read via `Tag::findChild` -> `cdata()`):
    * `cg_state_changed`: `<cg_id>`, `<title>`, `<length>`, `<max_players>`, `<map>`, `<privacy>`
    * `player_state_changed`: `<cg_id>`, `<player_id>`, `<new_state>`, `<new_team>`, `<loadout>`
    * `player_joined_cg`: `<cg_id>`, `<new_player>`, `<nickname>`, `<loadout>`, `<teamid>`
    * `player_leave_cg`: `<cg_id>`, `<playerid>`
    * `cg_member_removed`: `<cg_id>`, `<removed_player>`
    * `new_cg_owner`: `<cg_id>`, `<previous_owner>`, `<new_owner>`
    * `cg_invite`: `<cg_id>`, `<cg_owner_nickname>`, `<cg_owner_user_id>`
    * `cg_chatroom_created`: `<cg_id>`, `<chat_room_jid>`
    * `cg_starting`: `<cg_id>`
    * `cg_terminating`: `<cg_id>`
"""

import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any
from aiohttp import web

from server.config import get_catalog_meta, load_server_config, resolve_public_host
from server.db.database import db
from server.handlers.auth_handler import read_json_body, resolve_request_user
from server.handlers.mm_party_handler import (
    ReadyMatchAssignment,
    build_ai_bot_player_entry,
    build_battle_check_response,
    build_default_profile_mm_details,
)

logger = logging.getLogger("twa.cacugs")

CACUGS_XMPP_SENDER = "cacugs.xmpp.twa"


def _normalize_privacy(val: Any, default: str = "private") -> str:
    if isinstance(val, bool):
        return "private" if val else "public"
    if isinstance(val, (int, float)):
        return "private" if int(val) != 0 else "public"
    if isinstance(val, str):
        lv = val.strip().lower()
        if lv in ("private", "true", "1", "yes"):
            return "private"
        if lv in ("public", "false", "0", "no"):
            return "public"
    return default


def _playable_maps_list() -> list[str]:
    # Complete official MP Territory maps (`wad.pack/db/battles_tables`, `col[8] == 1`)
    # with full minimap, loading screen, and Territory respawn zones.
    official_territory = [
        "rubicon_territory",
        "salernum_territory",
        "alps_territory",
        "thermopylae_territory",
        "marathon_territory",
        "teutoburg_forest_territory",
        "capitoline_hill_territory",
        "capua_territory",
        "gergovia_territory",
        "germania_territory",
        "hadrians_wall_territory",
        "passage_of_augustus_territory",
    ]
    raw_maps = get_catalog_meta().get("maps", official_territory)
    avail = {m["key"] if isinstance(m, dict) else str(m) for m in raw_maps}
    valid = [m for m in official_territory if m in avail]
    return valid or official_territory


@dataclass
class CustomLobbyRoom:
    game_id: str
    owner_id: str
    title: str
    map_name: str = "salernum_territory"
    length_sec: int = 900
    max_players: int = 20
    privacy: str = "private"
    status: str = "waiting"  # "waiting" | "battle_ready"
    battle_key: str = ""
    players: dict[str, dict[str, Any]] = field(default_factory=dict)  # uid -> player dict
    assignment: ReadyMatchAssignment | None = None
    created_at: float = field(default_factory=time.time)


class CustomBattleManager:
    def __init__(self, app: web.Application):
        self.app = app
        self._next_lobby_id = 1001
        self.lobbies: dict[str, CustomLobbyRoom] = {}
        self.user_lobby: dict[str, str] = {}  # uid -> game_id

    def serialize_lobby(
        self,
        lobby: CustomLobbyRoom,
        request: web.Request,
        include_assignment_bots: bool = False,
    ) -> dict[str, Any]:
        cfg = load_server_config()
        host, _ = resolve_public_host(request.headers.get("Host"))
        relay = request.app.get("relay")
        relay_port = int(getattr(relay, "tcp_port", cfg.get("relay_tcp_port", 55564)))
        maps_list = _playable_maps_list()
        active_map = (
            lobby.assignment.map_name
            if (include_assignment_bots and lobby.assignment)
            else lobby.map_name
        )
        if active_map and active_map not in maps_list:
            maps_list = [active_map] + maps_list

        players_out = list(lobby.players.values())
        if include_assignment_bots and lobby.assignment:
            existing_uids = {str(p.get("user_id")) for p in players_out}
            for t_idx, t_players in enumerate(lobby.assignment.teams):
                # Verified at `game.dll+0x10b3602d`..`0x10b36168`: CACUGS `team_id` is 1-based!
                # `team_id == 1` -> `[ebp-0x70]` -> Alliance 0 (Team 1)
                # `team_id == 2` -> `[ebp-0x80]` -> Alliance 1 (Team 2)
                cg_team_id = 1 if t_idx == 0 else 2
                for tp in t_players:
                    t_uid = str(tp.get("user_id"))
                    if t_uid not in existing_uids:
                        p_copy = dict(tp)
                        p_copy["team_id"] = cg_team_id
                        players_out.append(p_copy)
                        existing_uids.add(t_uid)

        return {
            "game_id": lobby.game_id,
            "owner_id": lobby.owner_id,
            "settings": {
                "title": lobby.title,
                "length": int(lobby.length_sec),
                "map": active_map,
                "max_players": int(lobby.max_players),
                "privacy": lobby.privacy,
                "status": lobby.status,
            },
            "maps": maps_list,
            "relay_server": f"{host}:{relay_port}",
            "battle_key": lobby.battle_key or f"{int(time.time()):08x}{random.randint(0, 0xFFFFFFFF):08x}",
            "teams": [
                {"team_id": 1, "team_name": "Team 1"},
                {"team_id": 2, "team_name": "Team 2"},
            ],
            "players": players_out,
        }

    async def push_cg_state_changed(self, lobby: CustomLobbyRoom):
        xmpp = self.app.get("xmpp")
        if not xmpp:
            return
        await xmpp.broadcast_arena_notification(
            list(lobby.players.keys()),
            "cg_state_changed",
            sender=CACUGS_XMPP_SENDER,
            children={
                "cg_id": lobby.game_id,
                "title": lobby.title,
                "length": str(int(lobby.length_sec)),
                "max_players": str(int(lobby.max_players)),
                "map": lobby.map_name,
                "privacy": lobby.privacy,
            },
        )

    async def push_player_state_changed(self, lobby: CustomLobbyRoom, uid: str):
        xmpp = self.app.get("xmpp")
        if not xmpp or uid not in lobby.players:
            return
        p = lobby.players[uid]
        pmd = p.get("profile_matchmaking_details") or {}
        await xmpp.broadcast_arena_notification(
            list(lobby.players.keys()),
            "player_state_changed",
            sender=CACUGS_XMPP_SENDER,
            children={
                "cg_id": lobby.game_id,
                "player_id": uid,
                "new_state": "ready" if p.get("ready") else "not_ready",
                "new_team": str(int(p.get("team_id", 0))),
                "loadout": json.dumps(pmd, separators=(",", ":")),
            },
        )


def _make_lobby_player(uid: str, display_name: str, team_id: int, pmd: dict[str, Any], ready: bool = False) -> dict[str, Any]:
    return {
        "user_id": uid,
        "display_name": display_name,
        "team_id": int(team_id),
        "is_ai": False,
        "ready": bool(ready),
        "online_status": "connected",
        "profile_matchmaking_details": pmd,
        "matchmaking_details": {"profile_matchmaking_details": pmd},
    }


async def handle_cg_create(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    cb: CustomBattleManager = request.app["custom_battles"]
    logger.info(f"[CACUGS CREATE] uid={uid} body={str(body)[:500]}")

    # Clean up any stale lobby previously owned by this user
    prev_gid = cb.user_lobby.pop(uid, None)
    if prev_gid and prev_gid in cb.lobbies:
        prev_lob = cb.lobbies[prev_gid]
        prev_lob.players.pop(uid, None)
        if not prev_lob.players:
            cb.lobbies.pop(prev_gid, None)

    # Pure numeric ID (not "cg_1001") so `Picking seasons` (`0x10b5818e` base-16 parse)
    # and `mp_online_voice` (`session_create`) parse cleanly!
    gid = str(cb._next_lobby_id)
    cb._next_lobby_id += 1

    settings_in = body.get("settings") if isinstance(body.get("settings"), dict) else body
    maps_list = _playable_maps_list()
    default_map = maps_list[0] if maps_list else "rubicon_territory"

    title = str(settings_in.get("title") or body.get("title") or f"{user['display_name']}'s Battle")
    map_name = str(settings_in.get("map") or body.get("map") or default_map)
    length_sec = int(settings_in.get("length") or body.get("length") or 900)
    max_players = int(settings_in.get("max_players") or body.get("max_players") or 20)
    privacy_raw = settings_in.get("privacy") if "privacy" in settings_in else body.get("privacy")
    privacy = _normalize_privacy(privacy_raw, default="private")

    pmd = build_default_profile_mm_details(int(uid), body.get("matchmaking_details") or body)
    lobby = CustomLobbyRoom(
        game_id=gid,
        owner_id=uid,
        title=title,
        map_name=map_name,
        length_sec=length_sec,
        max_players=max_players,
        privacy=privacy,
        battle_key=f"{cb._next_lobby_id:08x}{random.randint(0, 0xFFFFFFFF):08x}",
        players={uid: _make_lobby_player(uid, user["display_name"], 1, pmd, ready=False)},
    )
    cb.lobbies[gid] = lobby
    cb.user_lobby[uid] = gid

    xmpp = request.app.get("xmpp")
    if xmpp:
        host, _ = resolve_public_host(request.headers.get("Host"))
        await xmpp.push_arena_notification(
            uid,
            "cg_chatroom_created",
            sender=CACUGS_XMPP_SENDER,
            children={"cg_id": gid, "chat_room_jid": f"{gid}@conference.{host}"},
        )

    serialized = cb.serialize_lobby(lobby, request)
    return web.json_response({"status": "ok", "result": serialized})


async def handle_cg_get_games(request: web.Request) -> web.Response:
    cb: CustomBattleManager = request.app["custom_battles"]
    games = [
        cb.serialize_lobby(lob, request)
        for lob in cb.lobbies.values()
        if lob.status == "waiting" and lob.privacy == "public"
    ]
    return web.json_response({"status": "ok", "result": games, "games": games})


async def handle_cg_join(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    cb: CustomBattleManager = request.app["custom_battles"]
    logger.info(f"[CACUGS JOIN] uid={uid} body={str(body)[:300]}")

    gid = str(body.get("game_id") or body.get("cg_id") or "")
    lobby = cb.lobbies.get(gid)
    if not lobby and cb.lobbies:
        lobby = next(iter(cb.lobbies.values()))
    if not lobby:
        return web.json_response({"status": "error", "message": "Lobby not found"}, status=404)

    t1 = sum(1 for p in lobby.players.values() if int(p["team_id"]) == 1)
    t2 = sum(1 for p in lobby.players.values() if int(p["team_id"]) == 2)
    team_id = 1 if t1 <= t2 else 2

    pmd = build_default_profile_mm_details(int(uid), body.get("matchmaking_details") or body)
    existing_players = [p_uid for p_uid in lobby.players.keys() if p_uid != uid]
    lobby.players[uid] = _make_lobby_player(uid, user["display_name"], team_id, pmd, ready=False)
    cb.user_lobby[uid] = lobby.game_id

    xmpp = request.app.get("xmpp")
    if xmpp and existing_players:
        await xmpp.broadcast_arena_notification(
            existing_players,
            "player_joined_cg",
            sender=CACUGS_XMPP_SENDER,
            children={
                "cg_id": lobby.game_id,
                "new_player": uid,
                "nickname": user["display_name"],
                "loadout": json.dumps(pmd, separators=(",", ":")),
                "teamid": str(team_id),
            },
        )

    serialized = cb.serialize_lobby(lobby, request)
    return web.json_response({"status": "ok", "result": serialized})


async def handle_cg_leave_or_destroy(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    cb: CustomBattleManager = request.app["custom_battles"]
    logger.info(f"[CACUGS LEAVE/DESTROY] path={request.path} uid={uid} body={str(body)[:300]}")

    gid = str(body.get("game_id") or body.get("cg_id") or cb.user_lobby.get(uid) or "")
    lobby = cb.lobbies.get(gid)
    if not lobby:
        cb.user_lobby.pop(uid, None)
        return web.json_response({"status": "ok", "result": "ok"})

    xmpp = request.app.get("xmpp")
    if "destroy" in request.path or (uid == lobby.owner_id and len(lobby.players) <= 1):
        all_uids = list(lobby.players.keys())
        for p_uid in all_uids:
            cb.user_lobby.pop(p_uid, None)
        cb.lobbies.pop(gid, None)
        if xmpp:
            await xmpp.broadcast_arena_notification(
                all_uids,
                "cg_terminating",
                sender=CACUGS_XMPP_SENDER,
                children={"cg_id": lobby.game_id},
            )
    else:
        prev_owner = lobby.owner_id
        lobby.players.pop(uid, None)
        cb.user_lobby.pop(uid, None)
        remaining = list(lobby.players.keys())
        if xmpp and remaining:
            await xmpp.broadcast_arena_notification(
                remaining,
                "player_leave_cg",
                sender=CACUGS_XMPP_SENDER,
                children={"cg_id": lobby.game_id, "playerid": uid},
            )
        if not remaining:
            cb.lobbies.pop(gid, None)
        elif lobby.owner_id == uid:
            lobby.owner_id = remaining[0]
            if xmpp:
                await xmpp.broadcast_arena_notification(
                    remaining,
                    "new_cg_owner",
                    sender=CACUGS_XMPP_SENDER,
                    children={
                        "cg_id": lobby.game_id,
                        "previous_owner": prev_owner,
                        "new_owner": lobby.owner_id,
                    },
                )

    return web.json_response({"status": "ok", "result": "ok"})


async def handle_cg_modify(request: web.Request) -> web.Response:
    """
    Handles `/change_team`, `/change_squad`, `/change_game_settings`, `/invite`, `/kick_player`, `/ready`, `/unready`.
    """
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    cb: CustomBattleManager = request.app["custom_battles"]
    logger.info(f"[CACUGS MODIFY] path={request.path} uid={uid} body={str(body)[:500]}")

    gid = str(body.get("game_id") or body.get("cg_id") or cb.user_lobby.get(uid) or "")
    lobby = cb.lobbies.get(gid)
    if not lobby:
        return web.json_response({"status": "ok", "result": "ok"})

    path = request.path
    xmpp = request.app.get("xmpp")

    if "change_team" in path:
        if uid in lobby.players:
            raw_team = body.get("team_id") if "team_id" in body else body.get("new_team")
            if raw_team is not None:
                nt = int(raw_team)
                new_team = nt if nt in (1, 2) else (1 if nt == 0 else 2)
            else:
                cur_t = int(lobby.players[uid]["team_id"])
                new_team = 2 if cur_t == 1 else 1
            lobby.players[uid]["team_id"] = new_team
            await cb.push_player_state_changed(lobby, uid)
    elif "change_squad" in path:
        if uid in lobby.players:
            pmd = build_default_profile_mm_details(int(uid), body.get("matchmaking_details") or body)
            lobby.players[uid]["profile_matchmaking_details"] = pmd
            lobby.players[uid]["matchmaking_details"] = {"profile_matchmaking_details": pmd}
            await cb.push_player_state_changed(lobby, uid)
    elif "change_game_settings" in path:
        s_in = body.get("settings") if isinstance(body.get("settings"), dict) else body
        if s_in.get("map") or body.get("map"):
            lobby.map_name = str(s_in.get("map") or body.get("map"))
        if "title" in s_in or "title" in body:
            t_val = s_in.get("title") if "title" in s_in else body.get("title")
            if t_val is not None:
                lobby.title = str(t_val)
        if "length" in s_in or "length" in body:
            l_val = s_in.get("length") if "length" in s_in else body.get("length")
            if l_val is not None:
                lobby.length_sec = int(l_val)
        if "max_players" in s_in or "max_players" in body:
            m_val = s_in.get("max_players") if "max_players" in s_in else body.get("max_players")
            if m_val is not None:
                lobby.max_players = int(m_val)
        if "privacy" in s_in or "privacy" in body:
            p_val = s_in.get("privacy") if "privacy" in s_in else body.get("privacy")
            lobby.privacy = _normalize_privacy(p_val, default=lobby.privacy)
        await cb.push_cg_state_changed(lobby)
    elif "unready" in path:
        if uid in lobby.players:
            lobby.players[uid]["ready"] = False
            await cb.push_player_state_changed(lobby, uid)
    elif "ready" in path:
        if uid in lobby.players:
            lobby.players[uid]["ready"] = True
            await cb.push_player_state_changed(lobby, uid)
            # If every player in the lobby is ready (including solo testing!), launch after a 1.5s grace window
            # (cancelled automatically if anyone clicks UNREADY or leaves within 1.5s).
            if lobby.status == "waiting" and lobby.players and all(p.get("ready") for p in lobby.players.values()):
                async def _delayed_auto_start(target_gid: str, host_hdr: str | None):
                    await asyncio.sleep(1.5)
                    lob = cb.lobbies.get(target_gid)
                    if (
                        lob
                        and lob.status == "waiting"
                        and lob.players
                        and all(p.get("ready") for p in lob.players.values())
                    ):
                        await _launch_custom_lobby_battle(cb, request.app, lob)
                asyncio.create_task(_delayed_auto_start(lobby.game_id, request.headers.get("Host")))
    elif "kick_player" in path:
        target = str(body.get("target_user_id") or body.get("player_id") or body.get("user_id") or "")
        if target and target in lobby.players:
            all_uids = list(lobby.players.keys())
            lobby.players.pop(target, None)
            cb.user_lobby.pop(target, None)
            if xmpp:
                await xmpp.broadcast_arena_notification(
                    all_uids,
                    "cg_member_removed",
                    sender=CACUGS_XMPP_SENDER,
                    children={"cg_id": lobby.game_id, "removed_player": target},
                )
    elif "invite" in path:
        invitee = str(body.get("invitee_id") or body.get("friend_id") or body.get("target_user_id") or body.get("user_id") or "")
        if invitee and xmpp:
            await xmpp.push_arena_notification(
                invitee,
                "cg_invite",
                sender=CACUGS_XMPP_SENDER,
                children={
                    "cg_id": lobby.game_id,
                    "cg_owner_nickname": user["display_name"],
                    "cg_owner_user_id": uid,
                },
            )

    return web.json_response({"status": "ok", "result": "ok"})


async def _launch_custom_lobby_battle(
    cb: CustomBattleManager,
    app: web.Application,
    lobby: CustomLobbyRoom,
) -> str:
    if lobby.status == "battle_ready" and lobby.assignment:
        return lobby.battle_key

    participants: list[dict[str, Any]] = []
    team0: list[dict[str, Any]] = []
    team1: list[dict[str, Any]] = []

    for p_uid, p_obj in lobby.players.items():
        # CACUGS `team_id` is 1-based (`1` -> alliance 0, `2` -> alliance 1)
        raw_tid = int(p_obj.get("team_id", 1))
        t_idx = 0 if raw_tid <= 1 else 1
        squad = db.get_commander_squad_summary(int(p_uid))
        # Refresh latest squad setup before battle start
        pmd = build_default_profile_mm_details(int(p_uid))
        p_obj["profile_matchmaking_details"] = pmd
        p_obj["matchmaking_details"] = {"profile_matchmaking_details": pmd}
        participants.append(
            {
                "user_id": p_uid,
                "team": t_idx,
                "display_name": p_obj["display_name"],
                "commander_key": squad["commander_key"],
                "units": squad["units"],
            }
        )
        if t_idx == 0:
            team0.append(p_obj)
        else:
            team1.append(p_obj)

    # Ensure opposing team has at least 1 opponent (AI bot if solo testing a custom lobby!)
    has_ai_bots = False
    if not team0:
        team0.append(build_ai_bot_player_entry(1, 1))
        has_ai_bots = True
    if not team1:
        team1.append(build_ai_bot_player_entry(2, 1))
        has_ai_bots = True

    launch_map = lobby.map_name
    if has_ai_bots and not launch_map.endswith("_territory"):
        cand = f"{launch_map}_territory"
        launch_map = cand if cand in _playable_maps_list() else "salernum_territory"

    relay = app["relay"]
    room = relay.create_battle_room(
        mode="custom",
        map_name=launch_map,
        participants=participants,
        custom_game_id=lobby.game_id,
    )
    lobby.battle_key = room.battle_key
    lobby.status = "battle_ready"

    user_slots = {
        s.user_id: {"client_id": s.client_id, "secret": s.secret, "team": s.team}
        for s in room.players.values()
    }
    lobby.assignment = ReadyMatchAssignment(
        battle_id=room.battle_id,
        battle_key=room.battle_key,
        map_name=launch_map,
        mode="custom",
        teams=[team0, team1],
        user_slots=user_slots,
    )

    xmpp = app.get("xmpp")
    if xmpp:
        await xmpp.broadcast_arena_notification(
            list(lobby.players.keys()),
            "cg_starting",
            sender=CACUGS_XMPP_SENDER,
            children={"cg_id": lobby.game_id},
        )
    logger.info(
        f"[CACUGS LAUNCH] game_id={lobby.game_id} battle_id={room.battle_id} map={launch_map} "
        f"bkey={room.battle_key} humans={len(participants)}"
    )
    return room.battle_key


async def handle_cg_start_game(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    cb: CustomBattleManager = request.app["custom_battles"]
    logger.info(f"[CACUGS START_GAME] uid={uid} body={str(body)[:300]}")

    gid = str(body.get("game_id") or body.get("cg_id") or cb.user_lobby.get(uid) or "")
    lobby = cb.lobbies.get(gid)
    if not lobby:
        return web.json_response({"status": "error", "message": "Lobby not found"}, status=404)

    bkey = await _launch_custom_lobby_battle(cb, request.app, lobby)
    return web.json_response({"status": "ok", "result": "ok", "battle_key": bkey})


async def handle_cg_battle_check(request: web.Request) -> web.Response:
    """
    Verified against `game.dll+0x10b87c4e` -> `0x10b35710`:
      - Checks top-level `doc["result"] == "ok"`, then parses `doc` directly with the
        Custom Battle Lobby parser `0x10b35710` (`game_id`, `owner_id`, `settings`, `maps`,
        `relay_server`, `teams`, `battle_key`, `players`)!
    """
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    cb: CustomBattleManager = request.app["custom_battles"]
    logger.info(f"[CACUGS BATTLE_CHECK] uid={uid} body={str(body)[:300]}")

    gid = str(body.get("game_id") or body.get("cg_id") or cb.user_lobby.get(uid) or "")
    lobby = cb.lobbies.get(gid)
    if lobby and lobby.assignment:
        lobby_obj = cb.serialize_lobby(lobby, request, include_assignment_bots=True)
        resp = {
            "result": "ok",
            "status": "battle_ready",
            "user_id": uid,
            "battle_id": str(lobby.assignment.battle_id),
            **lobby_obj,
        }
        return web.json_response(resp)

    if lobby:
        lobby_obj = cb.serialize_lobby(lobby, request)
        return web.json_response({"result": "ok", "status": "waiting", "user_id": uid, **lobby_obj})

    return web.json_response(
        {
            "status": "error",
            "result": "error",
            "message": "Lobby not found",
            "user_id": uid,
        },
        status=404,
    )


async def handle_get_lobby_room(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    cb: CustomBattleManager = request.app["custom_battles"]
    gid = cb.user_lobby.get(uid)
    if gid and gid in cb.lobbies:
        return web.json_response({"status": "ok", "result": cb.serialize_lobby(cb.lobbies[gid], request)})
    return web.json_response({"status": "ok", "result": "none"})

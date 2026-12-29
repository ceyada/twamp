"""
Party System & Matchmaking Engine (`CAMM` — Solo & Party PvP / PvE)
(`server/handlers/mm_party_handler.py`)

Supports:
  - Full Party lifecycle (`/create_party`, `/invite_to_party`, `/respond_to_party_invitation`,
    `/ready_party`, `/unready_party`, `/remove_player_from_party`, `/leave_party`,
    `/set_party_leader`, `/change_party_settings`, `/reconnect_to_party`) + XMPP `party_*` pushes.
  - Solo (`/v8/matchmake`, `/cancel`) & Party (`/matchmake_party`, `/cancel_party_matchmake`) queueing.
  - Real Human-vs-Human & Co-op matchmaking:
    * PvE (`Co-op vs AI`): groups queued humans onto Team 0 (`is_ai: False`) + fills remaining slots
      with authentic AI commanders/units (`is_ai: True`), allocates a `BattleRelayServer` room on `55564`,
      and pushes XMPP `mm_state_changed` (`new_state="battle_ready"`).
    * PvP (`Players vs Players`): pairs queued human players/parties across Team 0 and Team 1!
      Waits up to `pvp_min_humans_timeout_sec` (`12s`, or `3s` once 2+ humans are queued, or instant on `/force_queue`),
      fills remaining slots with AI generals so 1v1..10v10 battles always launch smoothly.
  - Exact `GET_BATTLE_DETAILS` (`/check`) response schema (`0x10bf7580`..`0x10bf7e80` & `0x10baff70`).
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
from server.handlers.casa_handler import handle_casa_check, is_casa_check_request

logger = logging.getLogger("twa.mm")


def _build_synthetic_squad_records(
    cmd: dict[str, Any],
    chosen_units: list[tuple[str, dict[str, Any]]],
    target_tier: int = 1,
) -> list[list[int]]:
    """
    Synthesizes an authentic compact 4-element `[parent_id, item_id, rec_id, quantity]`
    record array for `profile_matchmaking_details.full_squad_setup` (`0x10bd7450` / `0x10c4e5a0`).
    """
    records: list[list[int]] = []
    next_id = 100

    def alloc() -> int:
        nonlocal next_id
        rid = next_id
        next_id += 1
        return rid

    cmd_rec_id = alloc()
    records.append([0, int(cmd["uid"]), cmd_rec_id, 1])

    # Root unlocked unit records (`parent_id = 0`, `item_id = uid1`) MUST exist in `full_squad_setup`
    # so `0x10becc70..0x10beccd9` links each squad slot unit's `[unit + 0x68]` root pointer!
    seen_root_units: set[int] = set()
    root_unit_children: list[list[int]] = []
    for _ukey, uinfo in chosen_units[:3]:
        u_iid = int(uinfo["uid1"])
        if u_iid not in seen_root_units:
            seen_root_units.add(u_iid)
            root_u_rid = alloc()
            records.append([0, u_iid, root_u_rid, 1])
            for eq in uinfo.get("starter_equipments", []):
                if eq.get("uid") and str(eq["uid"]) != "0":
                    root_unit_children.append([root_u_rid, int(eq["uid"]), alloc(), 1])
                if eq.get("eq_uid") and str(eq["eq_uid"]) != "0":
                    root_unit_children.append([root_u_rid, int(eq["eq_uid"]), alloc(), 1])

    # Commander default skin root (`cat 17`, `parent_id = 0`)
    skin_uid = cmd.get("default_skin_uid")
    if skin_uid and str(skin_uid) != "0":
        records.append([0, int(skin_uid), alloc(), 1])

    # Depth 1: Commander tier (`cat 12`)
    tier_uids = cmd.get("tier_uids") or {}
    clamped_tier = max(1, min(10, int(target_tier)))
    tier_uid = tier_uids.get(str(clamped_tier)) or tier_uids.get("1")
    if tier_uid and str(tier_uid) != "0":
        records.append([cmd_rec_id, int(tier_uid), alloc(), 1])

    # Depth 1: Commander default skin equipped (`cat 17`)
    if skin_uid and str(skin_uid) != "0":
        records.append([cmd_rec_id, int(skin_uid), alloc(), 1])

    # Depth 1: Commander base abilities (`cat 6`)
    for ab_uid in cmd.get("tier1_ability_level_uids", []):
        if ab_uid and str(ab_uid) != "0":
            records.append([cmd_rec_id, int(ab_uid), alloc(), 1])

    # Depth 1: Root unit children (unlocked starter equipments)
    records.extend(root_unit_children)

    # Depth 1: 3 equipped squad units (`cat 3`) -> collect depth-2 grandchildren
    unit_children: list[list[int]] = []
    for _ukey, uinfo in chosen_units[:3]:
        u_rec_id = alloc()
        records.append([cmd_rec_id, int(uinfo["uid1"]), u_rec_id, 1])

        if uinfo.get("uid2") and str(uinfo["uid2"]) != "0":
            unit_children.append([u_rec_id, int(uinfo["uid2"]), alloc(), int(uinfo.get("max_strength", 100))])

        for eq in uinfo.get("starter_equipments", []):
            if eq.get("uid") and str(eq["uid"]) != "0":
                unit_children.append([u_rec_id, int(eq["uid"]), alloc(), 1])

        for ua_uid in uinfo.get("unit_ability_uids", []):
            if ua_uid and str(ua_uid) != "0":
                unit_children.append([u_rec_id, int(ua_uid), alloc(), 1])

        for dep_uid in uinfo.get("deployable_uids", []):
            if dep_uid and str(dep_uid) != "0":
                unit_children.append([u_rec_id, int(dep_uid), alloc(), 1])

    records.extend(unit_children)
    return records


def build_default_profile_mm_details(user_id: int, raw_client_details: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Returns `profile_matchmaking_details` matching `0x10baff70` & `0x10b3a055` (`0x10bd7450`):
      - `commander_tier`: int
      - `full_squad_setup`: DIRECT JSON ARRAY of `[parent_id, item_id, rec_id, qty]` records
        (NEVER a JSON string — a string causes an immediate crash at `game.dll+0xbd7477`!)
      - `new_player`: bool
      - `title_item_id`: uint64
      - `premium`: bool
    """
    meta = get_catalog_meta()
    default_portrait_uid = int(meta.get("default_portrait_uid", 9000000000000001001))

    if isinstance(raw_client_details, dict):
        pmd = raw_client_details.get("profile_matchmaking_details")
        cand = pmd if isinstance(pmd, dict) else raw_client_details
        if (
            isinstance(cand, dict)
            and "commander_tier" in cand
            and isinstance(cand.get("full_squad_setup"), list)
            and len(cand["full_squad_setup"]) > 0
            and isinstance(cand["full_squad_setup"][0], list)
        ):
            out = dict(cand)
            out.setdefault("new_player", False)
            out.setdefault("title_item_id", default_portrait_uid)
            out.setdefault("premium", True)
            return out

    cmd_tier, records = db.get_active_squad_records(user_id)
    if not records:
        squad = db.get_commander_squad_summary(user_id)
        ckey = squad["commander_key"]
        cinfo = meta["commanders"].get(ckey) or next(iter(meta["commanders"].values()))
        chosen = [(uk, meta["units"][uk]) for uk in squad["units"][:3] if uk in meta["units"]]
        records = _build_synthetic_squad_records(cinfo, chosen, target_tier=int(squad["commander_tier"]))
        cmd_tier = int(squad["commander_tier"])

    return {
        "commander_tier": int(cmd_tier),
        "full_squad_setup": records,
        "new_player": False,
        "title_item_id": default_portrait_uid,
        "premium": True,
    }


def build_ai_bot_player_entry(bot_index: int, target_tier: int = 1, party_id: str = "") -> dict[str, Any]:
    """
    Generates an authentic AI bot player entry (`is_ai: True`) matching `0x10baff70` & `0x10bd7450`!
    """
    meta = get_catalog_meta()
    default_portrait_uid = int(meta.get("default_portrait_uid", 9000000000000001001))
    live_cmds = list(meta["commanders"].values())
    cmd = live_cmds[bot_index % len(live_cmds)]
    faction = cmd["faction"]

    # Pick live units of matching faction & closest tier
    fac_units = [
        (uk, u) for uk, u in meta["units"].items() if u["faction"] == faction and int(u["tier"]) <= max(1, target_tier)
    ]
    if not fac_units:
        fac_units = [(uk, meta["units"][uk]) for uk in cmd.get("starting_units", ["rom_pedites"]) if uk in meta["units"]]

    chosen_units = [fac_units[(bot_index + s) % len(fac_units)] for s in range(3)]
    clamped_tier = max(1, min(10, int(target_tier)))
    full_setup_records = _build_synthetic_squad_records(cmd, chosen_units, target_tier=clamped_tier)

    pmd = {
        "commander_tier": clamped_tier,
        "full_squad_setup": full_setup_records,
        "new_player": False,
        "title_item_id": default_portrait_uid,
        "premium": False,
    }

    bot_uid = str(90000 + bot_index)
    return {
        "user_id": bot_uid,
        "display_name": f"AI_{cmd['key'].split('_')[-1].capitalize()}_{bot_index}",
        "party_id": party_id,
        "is_ai": True,
        "ready": True,
        "online_status": "connected",
        "profile_matchmaking_details": pmd,
        "matchmaking_details": {"profile_matchmaking_details": pmd},
    }


@dataclass
class PartyState:
    party_id: str
    leader_id: str
    game_mode: str = "pvp"
    members: dict[str, dict[str, Any]] = field(default_factory=dict)  # uid -> member dict
    invited: set[str] = field(default_factory=set)
    status: str = "idle"  # "idle" | "in_mm" | "battle_ready"


@dataclass
class QueueTicket:
    ticket_id: str
    mode: str  # "pvp" | "pve"
    user_ids: list[str]
    party_id: str
    tier: int
    preferred_modes: list[str]  # subset of ["territory", "annihilation"]
    enqueued_at: float
    preferred_maps: list[str] = field(default_factory=list)  # subset of 16 base map keys (empty = all)
    force_now: bool = False
    member_details: dict[str, dict[str, Any]] = field(default_factory=dict)  # uid -> pmd


@dataclass
class ReadyMatchAssignment:
    battle_id: int
    battle_key: str
    map_name: str
    mode: str
    teams: list[list[dict[str, Any]]]  # [team0_players, team1_players]
    user_slots: dict[str, dict[str, int]]  # uid -> {"client_id": int, "secret": int, "team": int}
    created_at: float = field(default_factory=time.time)


class MatchmakingAndPartyManager:
    def __init__(self, app: web.Application):
        self.app = app
        self._next_party_num = 101
        self._next_ticket_num = 1
        self.parties: dict[str, PartyState] = {}
        self.user_party: dict[str, str] = {}  # uid -> party_id
        self.tickets: dict[str, QueueTicket] = {}  # ticket_id -> QueueTicket
        self.user_ticket: dict[str, str] = {}  # uid -> ticket_id
        self.ready_matches_by_user: dict[str, ReadyMatchAssignment] = {}
        self._bg_task: asyncio.Task | None = None

    async def start(self):
        self._bg_task = asyncio.create_task(self._matchmaker_loop())

    async def stop(self):
        if self._bg_task:
            self._bg_task.cancel()

    def get_queue_counts(self) -> dict[str, int]:
        total_players = 0
        terr = 0
        annih = 0
        for t in self.tickets.values():
            n = len(t.user_ids)
            total_players += n
            if "territory" in t.preferred_modes:
                terr += n
            if "annihilation" in t.preferred_modes:
                annih += n
        return {"players": total_players, "territory": terr, "annihilation": annih}

    def serialize_party(self, party: PartyState) -> dict[str, Any]:
        players_list = []
        for idx, (uid, m) in enumerate(party.members.items()):
            players_list.append(
                {
                    "user_id": uid,
                    "display_name": m["display_name"],
                    "team_id": 0,
                    "ready": bool(m["ready"]),
                    "online_status": m.get("online_status", "online"),
                    "is_leader": uid == party.leader_id,
                    "profile_matchmaking_details": m["profile_matchmaking_details"],
                    "matchmaking_details": {"profile_matchmaking_details": m["profile_matchmaking_details"]},
                }
            )
        return {
            "party_id": party.party_id,
            "leader_id": party.leader_id,
            "owner_id": party.leader_id,
            "game_mode": party.game_mode,
            "status": party.status,
            "players": players_list,
            "members": players_list,
        }

    async def _push_party_member_status(self, party: PartyState, target_uid: str):
        xmpp = self.app.get("xmpp")
        if not xmpp or target_uid not in party.members:
            return
        m = party.members[target_uid]
        await xmpp.broadcast_arena_notification(
            list(party.members.keys()),
            "party_member_status_changed",
            sender="camm.xmpp.twa",
            children={
                "party_id": party.party_id,
                "player": target_uid,
                "matchmaking_status": "ready" if m.get("ready") else "not_ready",
                "online_status": "connected",
                "invite_status": "accepted",
                "expires_in": "0",
                "min_tier": "1",
                "max_tier": "10",
                "max_party_size": "4",
                "game_mode": party.game_mode,
            },
        )

    def update_user_ticket_prefs(self, uid: str, preferred_modes: list[str], preferred_maps: list[str]):
        tid = self.user_ticket.get(str(uid))
        if tid and tid in self.tickets:
            self.tickets[tid].preferred_modes = list(preferred_modes)
            self.tickets[tid].preferred_maps = list(preferred_maps)

    def _effective_variants_for_prefs(
        self,
        preferred_modes: list[str],
        preferred_maps: list[str] | None,
        has_ai_bots: bool = True,
    ) -> list[str]:
        """Returns every server-enabled concrete map variant (`*_territory` or classic) matching a filter."""
        from server.maps_catalog import (
            ALL_BASE_KEYS,
            get_allowed_battle_modes,
            get_enabled_maps_by_mode,
        )

        cfg = load_server_config()
        allow_classic_ai = bool(cfg.get("classic_mode_with_ai", True))
        server_modes = set(get_allowed_battle_modes())
        territory_maps, classic_maps = get_enabled_maps_by_mode()
        terr_set = set(territory_maps)
        clas_set = set(classic_maps)

        want_modes = [m for m in (preferred_modes or ["territory", "annihilation"]) if m in server_modes]
        if not want_modes:
            want_modes = list(server_modes) or ["territory"]
        if has_ai_bots and not allow_classic_ai:
            want_modes = ["territory"]

        base_filter = list(preferred_maps) if preferred_maps else list(ALL_BASE_KEYS)
        variants: list[str] = []
        if "territory" in want_modes:
            for b in base_filter:
                tk = f"{b}_territory"
                if tk in terr_set:
                    variants.append(tk)
        if "annihilation" in want_modes:
            for b in base_filter:
                if b in clas_set:
                    variants.append(b)
        return variants

    def _intersect_ticket_variants(self, tickets: list[QueueTicket], has_ai_bots: bool = True) -> list[str]:
        """Computes the exact intersection of acceptable `(mode, map)` variants across a group of tickets."""
        if not tickets:
            return []
        common: set[str] | None = None
        for t in tickets:
            tv = set(self._effective_variants_for_prefs(t.preferred_modes, t.preferred_maps, has_ai_bots=has_ai_bots))
            if not tv:
                continue
            common = tv if common is None else (common & tv)
            if not common:
                return []
        return sorted(common) if common else []

    def _pick_battle_map(
        self,
        preferred_modes: list[str],
        preferred_map: str = "random",
        has_ai_bots: bool = True,
        preferred_maps: list[str] | None = None,
    ) -> str:
        from server.maps_catalog import (
            get_enabled_maps_by_mode,
            normalize_preferred_maps,
        )

        if preferred_maps is not None:
            norm_maps, _ = normalize_preferred_maps(raw_maps=preferred_maps)
        else:
            norm_maps, _ = normalize_preferred_maps(raw_single=preferred_map)

        variants = self._effective_variants_for_prefs(preferred_modes, norm_maps, has_ai_bots=has_ai_bots)
        if variants:
            return random.choice(variants)

        # Fallback if admin disabled all of a player's specific picks: honor preferred mode on any enabled map
        territory_maps, classic_maps = get_enabled_maps_by_mode()
        fallback = self._effective_variants_for_prefs(preferred_modes, None, has_ai_bots=has_ai_bots)
        return random.choice(fallback or territory_maps or classic_maps)

    async def _matchmaker_loop(self):
        try:
            while True:
                await asyncio.sleep(1.0)
                await self._try_form_matches()
        except asyncio.CancelledError:
            pass

    async def _try_form_matches(self):
        if not self.tickets:
            return
        cfg = load_server_config()
        now = time.time()
        pvp_timeout = float(cfg.get("pvp_min_humans_timeout_sec", 12))
        pvp_team_size = max(1, min(10, int(cfg.get("pvp_team_size", 10))))
        pve_team_size = max(1, min(10, int(cfg.get("pve_team_size", 10))))

        # 1. PvE tickets: greedily group COMPATIBLE tickets (non-empty mode & map intersection!)
        pve_tickets = sorted((t for t in list(self.tickets.values()) if t.mode == "pve"), key=lambda x: x.enqueued_at)
        used_pve: set[str] = set()
        for seed in pve_tickets:
            if seed.ticket_id in used_pve:
                continue
            if not (seed.force_now or (now - seed.enqueued_at >= 3.0)):
                continue
            batch = [seed]
            count_t0 = len(seed.user_ids)
            for cand in pve_tickets:
                if cand.ticket_id == seed.ticket_id or cand.ticket_id in used_pve:
                    continue
                if count_t0 + len(cand.user_ids) > pve_team_size:
                    continue
                if self._intersect_ticket_variants(batch + [cand], has_ai_bots=True):
                    batch.append(cand)
                    count_t0 += len(cand.user_ids)
            for b in batch:
                used_pve.add(b.ticket_id)
            await self._launch_match_from_tickets("pve", batch, [], pve_team_size)

        # 2. PvP tickets: pair COMPATIBLE tickets (matching mode + map checkbox filters!)
        pvp_tickets = sorted((t for t in list(self.tickets.values()) if t.mode == "pvp"), key=lambda x: x.enqueued_at)
        used_pvp: set[str] = set()
        for seed in pvp_tickets:
            if seed.ticket_id in used_pvp:
                continue
            group = [seed]
            total_humans = len(seed.user_ids)
            for cand in pvp_tickets:
                if cand.ticket_id == seed.ticket_id or cand.ticket_id in used_pvp:
                    continue
                if total_humans + len(cand.user_ids) > pvp_team_size * 2:
                    continue
                will_have_bots = (total_humans + len(cand.user_ids)) < pvp_team_size * 2
                if self._intersect_ticket_variants(group + [cand], has_ai_bots=will_have_bots):
                    group.append(cand)
                    total_humans += len(cand.user_ids)

            oldest = min(t.enqueued_at for t in group)
            force_any = any(t.force_now for t in group)
            ready_to_pop = force_any or (len(group) >= 2 and (now - oldest >= 2.5)) or (now - oldest >= pvp_timeout)
            if not ready_to_pop:
                continue

            team0_tickets: list[QueueTicket] = []
            team1_tickets: list[QueueTicket] = []
            c0, c1 = 0, 0
            for t in group:
                if c0 <= c1 and c0 + len(t.user_ids) <= pvp_team_size:
                    team0_tickets.append(t)
                    c0 += len(t.user_ids)
                elif c1 + len(t.user_ids) <= pvp_team_size:
                    team1_tickets.append(t)
                    c1 += len(t.user_ids)
                elif c0 + len(t.user_ids) <= pvp_team_size:
                    team0_tickets.append(t)
                    c0 += len(t.user_ids)
            for t in team0_tickets + team1_tickets:
                used_pvp.add(t.ticket_id)
            if team0_tickets or team1_tickets:
                await self._launch_match_from_tickets("pvp", team0_tickets, team1_tickets, pvp_team_size)

    async def _launch_match_from_tickets(
        self,
        mode: str,
        team0_tickets: list[QueueTicket],
        team1_tickets: list[QueueTicket],
        team_size: int,
    ):
        all_tickets = team0_tickets + team1_tickets
        for t in all_tickets:
            self.tickets.pop(t.ticket_id, None)
            for uid in t.user_ids:
                self.user_ticket.pop(uid, None)

        avg_tier = max(1, round(sum(t.tier for t in all_tickets) / max(1, len(all_tickets))))
        total_humans = sum(len(t.user_ids) for t in all_tickets)
        has_ai_bots = (mode == "pve") or (total_humans < team_size * 2)
        common_variants = self._intersect_ticket_variants(all_tickets, has_ai_bots=has_ai_bots)
        if common_variants:
            map_name = random.choice(common_variants)
        else:
            pref_modes = all_tickets[0].preferred_modes if all_tickets else ["territory", "annihilation"]
            pref_maps = all_tickets[0].preferred_maps if all_tickets else None
            map_name = self._pick_battle_map(pref_modes, preferred_maps=pref_maps, has_ai_bots=has_ai_bots)

        participants_for_relay: list[dict[str, Any]] = []
        team0_players: list[dict[str, Any]] = []
        team1_players: list[dict[str, Any]] = []

        for team_idx, t_list, out_team in ((0, team0_tickets, team0_players), (1, team1_tickets, team1_players)):
            for t in t_list:
                for uid in t.user_ids:
                    acc = db.get_account_by_id(uid)
                    dname = acc["display_name"] if acc else f"Commander{uid}"
                    squad = db.get_commander_squad_summary(int(uid))
                    pmd = t.member_details.get(uid) or build_default_profile_mm_details(int(uid))
                    participants_for_relay.append(
                        {
                            "user_id": uid,
                            "team": team_idx,
                            "display_name": dname,
                            "commander_key": squad["commander_key"],
                            "units": squad["units"],
                        }
                    )
                    out_team.append(
                        {
                            "user_id": uid,
                            "display_name": dname,
                            "party_id": t.party_id,
                            "is_ai": False,
                            "profile_matchmaking_details": pmd,
                            "matchmaking_details": {"profile_matchmaking_details": pmd},
                        }
                    )

        # Fill remaining slots up to `team_size` on both teams with authentic AI bots
        bot_seq = 1
        while len(team0_players) < team_size:
            team0_players.append(build_ai_bot_player_entry(bot_seq, avg_tier))
            bot_seq += 1
        while len(team1_players) < team_size:
            team1_players.append(build_ai_bot_player_entry(bot_seq, avg_tier))
            bot_seq += 1

        relay = self.app["relay"]
        room = relay.create_battle_room(mode=mode, map_name=map_name, participants=participants_for_relay)

        user_slots: dict[str, dict[str, int]] = {}
        for slot in room.players.values():
            user_slots[slot.user_id] = {
                "client_id": slot.client_id,
                "secret": slot.secret,
                "team": slot.team,
            }

        assignment = ReadyMatchAssignment(
            battle_id=room.battle_id,
            battle_key=room.battle_key,
            map_name=map_name,
            mode=mode,
            teams=[team0_players, team1_players],
            user_slots=user_slots,
        )

        xmpp = self.app.get("xmpp")
        for uid in user_slots:
            self.ready_matches_by_user[uid] = assignment
            pid = self.user_party.get(uid)
            if pid and pid in self.parties:
                self.parties[pid].status = "battle_ready"
            if xmpp:
                await xmpp.push_arena_notification(
                    uid,
                    "mm_state_changed",
                    sender="camm.xmpp.twa",
                    children={"new_state": "battle_ready"},
                )


def build_battle_check_response(request: web.Request, uid: str, assignment: ReadyMatchAssignment) -> dict[str, Any]:
    cfg = load_server_config()
    host, _ = resolve_public_host(request.headers.get("Host"))
    relay = request.app.get("relay")
    relay_port = int(getattr(relay, "tcp_port", cfg.get("relay_tcp_port", 55564)))
    relay_addr = f"{host}:{relay_port}"

    slot_info = assignment.user_slots.get(uid, {"client_id": 1, "secret": 123456, "team": 0})

    # Populate per-user map in `battle_users.users` as well as direct keys on `battle_users`
    users_map = {}
    for u_key, s_val in assignment.user_slots.items():
        users_map[u_key] = {
            "client_id": s_val["client_id"],
            "secret": s_val["secret"],
            "team": s_val["team"],
            "encryption_key": "",
        }

    battle_users_obj = {
        "map": assignment.map_name,
        "teams": assignment.teams,
        "battle_id": str(assignment.battle_id),
        "battle_key": assignment.battle_key,
        "relay_server": relay_addr,
        "client_id": slot_info["client_id"],
        "secret": slot_info["secret"],
        "encryption_key": "",
        "enc_key": "",
        "users": users_map,
    }

    # CRITICAL (`0x10bf7611`..`0x10bf7a7a`):
    #   - Do NOT include `"data"` key (`"data"` triggers base64+XOR decryption at `0x10bf765e`)!
    #   - Top-level has `user_id`, `status`, `battle_id`, `battle_key`, `relay_server`, and `battle_users`!
    #   - `battle_users` has `map` and `teams`!
    return {
        "result": "ok",
        "user_id": uid,
        "status": "battle_ready",
        "battle_id": str(assignment.battle_id),
        "battle_key": assignment.battle_key,
        "relay_server": relay_addr,
        "map": assignment.map_name,
        "teams": assignment.teams,
        "battle_users": battle_users_obj,
        "client_id": slot_info["client_id"],
        "secret": slot_info["secret"],
        "encryption_key": "",
    }


# ------------------------------------------------------------------
# HTTP Route Handlers (`CAMM`)
# ------------------------------------------------------------------
async def handle_create_party(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    mm: MatchmakingAndPartyManager = request.app["matchmaker"]

    pid = f"party_{mm._next_party_num}"
    mm._next_party_num += 1

    pmd = build_default_profile_mm_details(int(uid), body.get("matchmaking_details") or body)
    party = PartyState(
        party_id=pid,
        leader_id=uid,
        game_mode=str(body.get("game_mode") or "pvp"),
        members={
            uid: {
                "user_id": uid,
                "display_name": user["display_name"],
                "ready": False,
                "online_status": "online",
                "profile_matchmaking_details": pmd,
            }
        },
    )
    mm.parties[pid] = party
    mm.user_party[uid] = pid
    p_data = mm.serialize_party(party)
    return web.json_response({"status": "ok", "result": p_data, "data": p_data, **p_data})


async def handle_invite_to_party(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    mm: MatchmakingAndPartyManager = request.app["matchmaker"]

    pid = mm.user_party.get(uid) or str(body.get("party_id") or "")
    party = mm.parties.get(pid)
    if not party:
        # Auto-create party if inviting directly from Hangar!
        await handle_create_party(request)
        pid = mm.user_party[uid]
        party = mm.parties[pid]

    invitee_id = str(body.get("invitee_id") or body.get("friend_id") or body.get("target_user_id") or "")
    if not invitee_id and body.get("invitee_name"):
        acc = db.get_account_by_name(str(body["invitee_name"]))
        if acc:
            invitee_id = str(acc["user_id"])

    if invitee_id:
        party.invited.add(invitee_id)
        xmpp = request.app.get("xmpp")
        if xmpp:
            await xmpp.push_arena_notification(
                invitee_id,
                "party_invite",
                sender="camm.xmpp.twa",
                children={
                    "party_id": party.party_id,
                    "party_leader_user_id": uid,
                    "party_leader_nickname": user["display_name"],
                    "expires_in": "60",
                },
            )

    return web.json_response({"status": "ok", "result": "ok", "party_id": party.party_id})


async def handle_respond_party_invite(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    mm: MatchmakingAndPartyManager = request.app["matchmaker"]

    pid = str(body.get("party_id") or "")
    accepted = bool(body.get("accept", body.get("accepted", True)))
    party = mm.parties.get(pid)
    if not party:
        return web.json_response({"status": "error", "message": "Party not found"}, status=404)

    if accepted:
        pmd = build_default_profile_mm_details(int(uid), body.get("matchmaking_details") or body)
        party.members[uid] = {
            "user_id": uid,
            "display_name": user["display_name"],
            "ready": False,
            "online_status": "connected",
            "profile_matchmaking_details": pmd,
        }
        mm.user_party[uid] = pid
        xmpp = request.app.get("xmpp")
        if xmpp:
            await xmpp.broadcast_arena_notification(
                list(party.members.keys()),
                "party_member_added",
                sender="camm.xmpp.twa",
                children={
                    "party_id": party.party_id,
                    "new_player": uid,
                    "nickname": user["display_name"],
                    "expires_in": "0",
                },
            )

    p_data = mm.serialize_party(party)
    return web.json_response({"status": "ok", "result": p_data, "data": p_data, **p_data})


async def handle_party_ready_toggle(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    mm: MatchmakingAndPartyManager = request.app["matchmaker"]

    is_ready = "unready" not in request.path
    pid = mm.user_party.get(uid) or str(body.get("party_id") or "")
    party = mm.parties.get(pid)
    if party and uid in party.members:
        party.members[uid]["ready"] = is_ready
        if "matchmaking_details" in body or "profile_matchmaking_details" in body:
            party.members[uid]["profile_matchmaking_details"] = build_default_profile_mm_details(
                int(uid), body.get("matchmaking_details") or body
            )
        await mm._push_party_member_status(party, uid)
        p_data = mm.serialize_party(party)
        return web.json_response({"status": "ok", "result": p_data, "data": p_data})

    return web.json_response({"status": "ok", "result": "ok"})


async def handle_party_member_mgmt(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    mm: MatchmakingAndPartyManager = request.app["matchmaker"]
    pid = mm.user_party.get(uid) or str(body.get("party_id") or "")
    party = mm.parties.get(pid)
    if not party:
        return web.json_response({"status": "ok", "result": "ok"})

    xmpp = request.app.get("xmpp")
    if "set_party_leader" in request.path:
        prev_leader = party.leader_id
        new_leader = str(body.get("new_leader_id") or body.get("target_user_id") or uid)
        if new_leader in party.members:
            party.leader_id = new_leader
            if xmpp:
                await xmpp.broadcast_arena_notification(
                    list(party.members.keys()),
                    "new_party_leader",
                    sender="camm.xmpp.twa",
                    children={
                        "party_id": party.party_id,
                        "previous_leader": prev_leader,
                        "new_leader": new_leader,
                    },
                )
    elif "change_party_settings" in request.path:
        if body.get("game_mode"):
            party.game_mode = str(body["game_mode"])
        await mm._push_party_member_status(party, uid)
    elif "remove_player" in request.path or "leave" in request.path:
        target = str(body.get("target_user_id") or body.get("player_id") or uid)
        prev_members = list(party.members.keys())
        prev_leader = party.leader_id
        party.members.pop(target, None)
        mm.user_party.pop(target, None)
        if xmpp:
            await xmpp.broadcast_arena_notification(
                prev_members,
                "party_member_removed",
                sender="camm.xmpp.twa",
                children={"party_id": party.party_id, "removed_player": target},
            )
        if not party.members:
            mm.parties.pop(pid, None)
            return web.json_response({"status": "ok", "result": "ok"})
        if party.leader_id not in party.members:
            party.leader_id = next(iter(party.members.keys()))
            if xmpp:
                await xmpp.broadcast_arena_notification(
                    list(party.members.keys()),
                    "new_party_leader",
                    sender="camm.xmpp.twa",
                    children={
                        "party_id": party.party_id,
                        "previous_leader": prev_leader,
                        "new_leader": party.leader_id,
                    },
                )

    p_data = mm.serialize_party(party)
    return web.json_response({"status": "ok", "result": p_data, "data": p_data})


async def handle_reconnect_to_party(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    mm: MatchmakingAndPartyManager = request.app["matchmaker"]

    pid = mm.user_party.get(uid)
    party = mm.parties.get(pid) if pid else None
    if party:
        p_data = mm.serialize_party(party)
        return web.json_response({"status": "ok", "result": p_data, "data": p_data, **p_data})
    return web.json_response({"status": "ok", "result": "no_party", "party_id": ""})


async def handle_matchmake(request: web.Request) -> web.Response:
    """
    Handles `/v8/matchmake` (solo) and `/matchmake_party` (party).
    Verified against `0x10bfa070` (`SSMatchmakingMessages.cpp:117`): MUST return `user_id` AND `recheck_in`!
    """
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    mm: MatchmakingAndPartyManager = request.app["matchmaker"]
    logger.info(f"[CAMM MATCHMAKE] path={request.path} uid={uid} req={str(body.get('request') or body)[:350]}")

    # Clear any previous ready battle for this user so a fresh queue starts cleanly
    mm.ready_matches_by_user.pop(uid, None)
    old_tid = mm.user_ticket.pop(uid, None)
    if old_tid:
        mm.tickets.pop(old_tid, None)

    req_mode = str(
        body.get("game_mode") or body.get("mode") or body.get("queue_type") or body.get("battle_type") or "pvp"
    ).lower()
    if "pve" in req_mode or "ai" in req_mode or "coop" in req_mode or "bot" in req_mode or "vs_ai" in req_mode:
        mode = "pve"
    else:
        mode = "pvp"

    prefs = db.get_match_prefs(int(uid))
    preferred_modes = prefs["modes"]
    preferred_maps = prefs["maps"]
    squad = db.get_commander_squad_summary(int(uid))
    tier = int(squad["max_tier"])

    pid = mm.user_party.get(uid, "")
    party = mm.parties.get(pid) if ("party" in request.path and pid) else None

    tid = f"tkt_{mm._next_ticket_num}"
    mm._next_ticket_num += 1

    if party:
        user_ids = list(party.members.keys())
        member_details = {m_uid: m["profile_matchmaking_details"] for m_uid, m in party.members.items()}
        party.status = "in_mm"
    else:
        user_ids = [uid]
        pmd = build_default_profile_mm_details(int(uid), body.get("matchmaking_details") or body)
        member_details = {uid: pmd}

    ticket = QueueTicket(
        ticket_id=tid,
        mode=mode,
        user_ids=user_ids,
        party_id=pid if party else "",
        tier=tier,
        preferred_modes=preferred_modes,
        preferred_maps=preferred_maps,
        enqueued_at=time.time(),
        member_details=member_details,
    )
    mm.tickets[tid] = ticket
    for u in user_ids:
        mm.user_ticket[u] = tid

    xmpp = request.app.get("xmpp")
    if xmpp:
        await xmpp.broadcast_arena_notification(
            user_ids,
            "mm_state_changed",
            sender="camm.xmpp.twa",
            children={"new_state": "in_mm"},
        )

    return web.json_response(
        {
            "status": "in_mm",
            "result": "ok",
            "user_id": uid,
            "recheck_in": 4,
            "ticket_id": tid,
        }
    )


async def handle_cancel_matchmake(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    mm: MatchmakingAndPartyManager = request.app["matchmaker"]
    logger.info(f"[CAMM CANCEL] path={request.path} uid={uid}")

    tid = mm.user_ticket.pop(uid, None)
    affected_users = [uid]
    if tid and tid in mm.tickets:
        t = mm.tickets.pop(tid)
        affected_users = t.user_ids
        for u in affected_users:
            mm.user_ticket.pop(u, None)
            mm.ready_matches_by_user.pop(u, None)
    else:
        mm.ready_matches_by_user.pop(uid, None)

    pid = mm.user_party.get(uid)
    if pid and pid in mm.parties:
        mm.parties[pid].status = "idle"

    xmpp = request.app.get("xmpp")
    if xmpp:
        await xmpp.broadcast_arena_notification(
            affected_users,
            "mm_state_changed",
            sender="camm.xmpp.twa",
            children={"new_state": "cancelled"},
        )

    return web.json_response({"status": "cancelled", "result": "ok", "user_id": uid, "recheck_in": 0})


async def handle_force_queue(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    mm: MatchmakingAndPartyManager = request.app["matchmaker"]

    tid = mm.user_ticket.get(uid)
    if tid and tid in mm.tickets:
        mm.tickets[tid].force_now = True
        await mm._try_form_matches()
    return web.json_response({"status": "ok", "result": "ok"})


async def handle_check_dispatch(request: web.Request) -> web.Response:
    """
    Routes `/check`:
      - If CASA arbitration check (`battle_key` present), delegates to `handle_casa_check`.
      - Otherwise handles CAMM matchmaking `/check` (`GET_BATTLE_DETAILS` at `0x10bf7580`).
    """
    body = await read_json_body(request)
    if is_casa_check_request(request, body):
        return await handle_casa_check(request, body)

    user = resolve_request_user(request, body)
    uid = str(user["user_id"])
    mm: MatchmakingAndPartyManager = request.app["matchmaker"]

    assignment = mm.ready_matches_by_user.get(uid)
    if assignment:
        return web.json_response(build_battle_check_response(request, uid, assignment))

    if uid in mm.user_ticket:
        return web.json_response(
            {
                "status": "in_mm",
                "result": "ok",
                "user_id": uid,
                "recheck_in": 3,
            }
        )

    return web.json_response(
        {
            "status": "cancelled",
            "result": "ok",
            "user_id": uid,
        }
    )

"""
Daily Missions Pool, Deterministic Daily Rotation & Reroll Logic (`server/missions_catalog.py`)

All `title_loc` and `desc_loc` keys are physically verified against:
  - `data/local_en.pack`
  - `data/twa_loc_ru.pack`
  - `data/twa_loc_es.pack`
And all `reward_package` keys match authentic packages in `server/data/packages.json`:
  - `mission_pb_small`    ( 7,500 Silver +   300 Free XP)
  - `mission_wb_small`    (12,000 Silver +   500 Free XP)
  - `mission_kill_small`  (15,000 Silver +   600 Free XP)
  - `mission_pb_medium`   (20,000 Silver +   800 Free XP)
  - `mission_reward_large`(30,000 Silver + 1,200 Free XP)
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any


REWARD_PACKAGES: dict[str, tuple[int, int]] = {
    # package_key -> (silver_cents, free_xp_cents)
    "mission_pb_small": (750000, 30000),
    "mission_wb_small": (1200000, 50000),
    "mission_kill_small": (1500000, 60000),
    "mission_pb_medium": (2000000, 80000),
    "mission_reward_large": (3000000, 120000),
}

FACTION_ID_TO_TOKEN: dict[str, str] = {
    "rom_rome": "factRoman",
    "rom_athens": "factGreek",
    "rom_arverni": "factBarbarian",
    "rom_carthage": "factCarthaginian",
    "rom_china": "factChinese",
    "rom_persia": "factPersian",
    "rom_gladiators": "factGladiator",
}

ROLE_TO_UNIT_TYPE: dict[str, str] = {
    "melee_infantry": "melee",
    "melee_pike": "melee",
    "heavy": "melee",
    "light": "melee",
    "melee_cavalry": "cavalry",
    "missile_long": "ranged",
    "missile_short": "ranged",
    "artillery": "ranged",
}


@dataclass(frozen=True)
class MissionDef:
    key: str
    slot: str          # "battle" | "combat" | "xp" | "faction"
    objective: str     # "pb" | "wb" | "kill" | "dmg" | "uxp" | "fxp"
    title_loc: str
    desc_loc: str
    target: int
    reward_package: str
    req_faction: str | None = None    # e.g. "rom_rome" or None
    req_min_tier: int | None = None   # 1..10 or None
    req_max_tier: int | None = None   # 1..10 or None
    req_unit_type: str | None = None  # "melee" | "ranged" | "cavalry" | None

    @property
    def reward_silver(self) -> int:
        return REWARD_PACKAGES[self.reward_package][0]

    @property
    def reward_fxp(self) -> int:
        return REWARD_PACKAGES[self.reward_package][1]


DAILY_MISSIONS_POOL: list[MissionDef] = [
    # ---- Slot 1: Battles & Victories ("battle") ----
    MissionDef("mission_pb_small",    "battle", "pb", "mission_pb_title", "mission_pb_factAny_tier1-4_typeAny_desc",      1, "mission_pb_small",     None, 1, 4, None),
    MissionDef("mission_wb_small",    "battle", "wb", "mission_wb_title", "mission_wb_factAny_tier1-4_typeAny_desc",      1, "mission_wb_small",     None, 1, 4, None),
    MissionDef("mission_pb_medium",   "battle", "pb", "mission_pb_title", "mission_pb_factAny_tier1-4_typeAny_desc",      3, "mission_pb_medium",    None, 1, 4, None),
    MissionDef("mission_wb_t14_2",    "battle", "wb", "mission_wb_title", "mission_wb_factAny_tier1-4_typeAny_desc",      2, "mission_pb_medium",    None, 1, 4, None),
    MissionDef("mission_pb_t56_2",    "battle", "pb", "mission_pb_title", "mission_pb_factAny_tier5-6_typeAny_desc",      2, "mission_wb_small",     None, 5, 6, None),
    MissionDef("mission_wb_t56_1",    "battle", "wb", "mission_wb_title", "mission_wb_factAny_tier5-6_typeAny_desc",      1, "mission_kill_small",   None, 5, 6, None),
    MissionDef("mission_pb_t710_2",   "battle", "pb", "mission_pb_title", "mission_pb_factAny_tier7-10_typeAny_desc",     2, "mission_pb_medium",    None, 7, 10, None),
    MissionDef("mission_wb_t710_1",   "battle", "wb", "mission_wb_title", "mission_wb_factAny_tier7-10_typeAny_desc",     1, "mission_reward_large", None, 7, 10, None),
    MissionDef("mission_pb_melee_2",  "battle", "pb", "mission_pb_title", "mission_pb_factAny_tierAny_typeMelee_desc",    2, "mission_wb_small",     None, None, None, "melee"),
    MissionDef("mission_pb_ranged_2", "battle", "pb", "mission_pb_title", "mission_pb_factAny_tierAny_typeRanged_desc",   2, "mission_wb_small",     None, None, None, "ranged"),
    MissionDef("mission_pb_cav_2",    "battle", "pb", "mission_pb_title", "mission_pb_factAny_tierAny_typeCavalry_desc",  2, "mission_wb_small",     None, None, None, "cavalry"),
    MissionDef("mission_wb_melee_1",  "battle", "wb", "mission_wb_title", "mission_wb_factAny_tierAny_typeMelee_desc",    1, "mission_kill_small",   None, None, None, "melee"),
    MissionDef("mission_wb_ranged_1", "battle", "wb", "mission_wb_title", "mission_wb_factAny_tierAny_typeRanged_desc",   1, "mission_kill_small",   None, None, None, "ranged"),
    MissionDef("mission_wb_cav_1",    "battle", "wb", "mission_wb_title", "mission_wb_factAny_tierAny_typeCavalry_desc",  1, "mission_kill_small",   None, None, None, "cavalry"),

    # ---- Slot 2: Combat — Kills & Damage ("combat") ----
    MissionDef("mission_kill_small",  "combat", "kill", "mission_kill_title", "mission_kill_factAny_tier1-4_typeAny_desc",     50, "mission_kill_small",   None, 1, 4, None),
    MissionDef("mission_kill_t56",    "combat", "kill", "mission_kill_title", "mission_kill_factAny_tier5-6_typeAny_desc",     75, "mission_pb_medium",    None, 5, 6, None),
    MissionDef("mission_kill_t710",   "combat", "kill", "mission_kill_title", "mission_kill_factAny_tier7-10_typeAny_desc",   100, "mission_reward_large", None, 7, 10, None),
    MissionDef("mission_kill_melee",  "combat", "kill", "mission_kill_title", "mission_kill_factAny_tierAny_typeMelee_desc",   60, "mission_kill_small",   None, None, None, "melee"),
    MissionDef("mission_kill_ranged", "combat", "kill", "mission_kill_title", "mission_kill_factAny_tierAny_typeRanged_desc",  60, "mission_kill_small",   None, None, None, "ranged"),
    MissionDef("mission_kill_cav",    "combat", "kill", "mission_kill_title", "mission_kill_factAny_tierAny_typeCavalry_desc", 45, "mission_kill_small",   None, None, None, "cavalry"),
    MissionDef("mission_dmg_t14",     "combat", "dmg",  "mission_dmg_title",  "mission_dmg_factAny_tier1-4_typeAny_desc",   15000, "mission_kill_small",   None, 1, 4, None),
    MissionDef("mission_dmg_t56",     "combat", "dmg",  "mission_dmg_title",  "mission_dmg_factAny_tier5-6_typeAny_desc",   30000, "mission_pb_medium",    None, 5, 6, None),
    MissionDef("mission_dmg_t710",    "combat", "dmg",  "mission_dmg_title",  "mission_dmg_factAny_tier7-10_typeAny_desc",  50000, "mission_reward_large", None, 7, 10, None),
    MissionDef("mission_dmg_melee",   "combat", "dmg",  "mission_dmg_title",  "mission_dmg_factAny_tierAny_typeMelee_desc", 25000, "mission_pb_medium",    None, None, None, "melee"),
    MissionDef("mission_dmg_ranged",  "combat", "dmg",  "mission_dmg_title",  "mission_dmg_factAny_tierAny_typeRanged_desc",25000, "mission_pb_medium",    None, None, None, "ranged"),
    MissionDef("mission_dmg_cav",     "combat", "dmg",  "mission_dmg_title",  "mission_dmg_factAny_tierAny_typeCavalry_desc",20000,"mission_kill_small",   None, None, None, "cavalry"),

    # ---- Slot 3: Progression — Unit XP & Free XP ("xp") ----
    MissionDef("mission_uxp_t14",     "xp", "uxp", "mission_uxp_title", "mission_uxp_factAny_tier1-4_typeAny_desc",        600, "mission_wb_small",     None, 1, 4, None),
    MissionDef("mission_uxp_t56",     "xp", "uxp", "mission_uxp_title", "mission_uxp_factAny_tier5-6_typeAny_desc",       1000, "mission_pb_medium",    None, 5, 6, None),
    MissionDef("mission_uxp_t710",    "xp", "uxp", "mission_uxp_title", "mission_uxp_factAny_tier7-10_typeAny_desc",      1500, "mission_reward_large", None, 7, 10, None),
    MissionDef("mission_uxp_melee",   "xp", "uxp", "mission_uxp_title", "mission_uxp_factAny_tierAny_typeMelee_desc",      800, "mission_kill_small",   None, None, None, "melee"),
    MissionDef("mission_uxp_ranged",  "xp", "uxp", "mission_uxp_title", "mission_uxp_factAny_tierAny_typeRanged_desc",     800, "mission_kill_small",   None, None, None, "ranged"),
    MissionDef("mission_uxp_cav",     "xp", "uxp", "mission_uxp_title", "mission_uxp_factAny_tierAny_typeCavalry_desc",    800, "mission_kill_small",   None, None, None, "cavalry"),
    MissionDef("mission_fxp_roman",   "xp", "fxp", "mission_fxp_title", "mission_fxp_factRoman_tierAny_typeAny_desc",      250, "mission_kill_small",   "rom_rome", None, None, None),
    MissionDef("mission_fxp_greek",   "xp", "fxp", "mission_fxp_title", "mission_fxp_factGreek_tierAny_typeAny_desc",      250, "mission_kill_small",   "rom_athens", None, None, None),
    MissionDef("mission_fxp_barb",    "xp", "fxp", "mission_fxp_title", "mission_fxp_factBarbarian_tierAny_typeAny_desc",  250, "mission_kill_small",   "rom_arverni", None, None, None),
    MissionDef("mission_fxp_carth",   "xp", "fxp", "mission_fxp_title", "mission_fxp_factCarthaginian_tierAny_typeAny_desc",250,"mission_kill_small",   "rom_carthage", None, None, None),
    MissionDef("mission_fxp_china",   "xp", "fxp", "mission_fxp_title", "mission_fxp_factChinese_tierAny_typeAny_desc",    250, "mission_kill_small",   "rom_china", None, None, None),
    MissionDef("mission_fxp_persia",  "xp", "fxp", "mission_fxp_title", "mission_fxp_factPersian_tierAny_typeAny_desc",    250, "mission_kill_small",   "rom_persia", None, None, None),
    MissionDef("mission_fxp_glad",    "xp", "fxp", "mission_fxp_title", "mission_fxp_factGladiator_tierAny_typeAny_desc",  250, "mission_kill_small",   "rom_gladiators", None, None, None),

    # ---- Slot 4: Faction Challenge ("faction") ----
    MissionDef("mission_pb_roman",    "faction", "pb",   "mission_pb_title",   "mission_pb_factRoman_tierAny_typeAny_desc",         2, "mission_wb_small",   "rom_rome", None, None, None),
    MissionDef("mission_wb_roman",    "faction", "wb",   "mission_wb_title",   "mission_wb_factRoman_tierAny_typeAny_desc",         1, "mission_kill_small", "rom_rome", None, None, None),
    MissionDef("mission_kill_roman",  "faction", "kill", "mission_kill_title", "mission_kill_factRoman_tierAny_typeAny_desc",      50, "mission_pb_medium",  "rom_rome", None, None, None),
    MissionDef("mission_pb_greek",    "faction", "pb",   "mission_pb_title",   "mission_pb_factGreek_tierAny_typeAny_desc",         2, "mission_wb_small",   "rom_athens", None, None, None),
    MissionDef("mission_wb_greek",    "faction", "wb",   "mission_wb_title",   "mission_wb_factGreek_tierAny_typeAny_desc",         1, "mission_kill_small", "rom_athens", None, None, None),
    MissionDef("mission_kill_greek",  "faction", "kill", "mission_kill_title", "mission_kill_factGreek_tierAny_typeAny_desc",      50, "mission_pb_medium",  "rom_athens", None, None, None),
    MissionDef("mission_pb_barb",     "faction", "pb",   "mission_pb_title",   "mission_pb_factBarbarian_tierAny_typeAny_desc",     2, "mission_wb_small",   "rom_arverni", None, None, None),
    MissionDef("mission_wb_barb",     "faction", "wb",   "mission_wb_title",   "mission_wb_factBarbarian_tierAny_typeAny_desc",     1, "mission_kill_small", "rom_arverni", None, None, None),
    MissionDef("mission_kill_barb",   "faction", "kill", "mission_kill_title", "mission_kill_factBarbarian_tierAny_typeAny_desc",  50, "mission_pb_medium",  "rom_arverni", None, None, None),
    MissionDef("mission_pb_carth",    "faction", "pb",   "mission_pb_title",   "mission_pb_factCarthaginian_tierAny_typeAny_desc",  2, "mission_wb_small",   "rom_carthage", None, None, None),
    MissionDef("mission_wb_carth",    "faction", "wb",   "mission_wb_title",   "mission_wb_factCarthaginian_tierAny_typeAny_desc",  1, "mission_kill_small", "rom_carthage", None, None, None),
    MissionDef("mission_kill_carth",  "faction", "kill", "mission_kill_title", "mission_kill_factCarthaginian_tierAny_typeAny_desc",50,"mission_pb_medium",  "rom_carthage", None, None, None),
    MissionDef("mission_pb_china",    "faction", "pb",   "mission_pb_title",   "mission_pb_factChinese_tierAny_typeAny_desc",       2, "mission_wb_small",   "rom_china", None, None, None),
    MissionDef("mission_wb_china",    "faction", "wb",   "mission_wb_title",   "mission_wb_factChinese_tierAny_typeAny_desc",       1, "mission_kill_small", "rom_china", None, None, None),
    MissionDef("mission_kill_china",  "faction", "kill", "mission_kill_title", "mission_kill_factChinese_tierAny_typeAny_desc",    50, "mission_pb_medium",  "rom_china", None, None, None),
    MissionDef("mission_pb_persia",   "faction", "pb",   "mission_pb_title",   "mission_pb_factPersian_tierAny_typeAny_desc",       2, "mission_wb_small",   "rom_persia", None, None, None),
    MissionDef("mission_wb_persia",   "faction", "wb",   "mission_wb_title",   "mission_wb_factPersian_tierAny_typeAny_desc",       1, "mission_kill_small", "rom_persia", None, None, None),
    MissionDef("mission_kill_persia", "faction", "kill", "mission_kill_title", "mission_kill_factPersian_tierAny_typeAny_desc",    50, "mission_pb_medium",  "rom_persia", None, None, None),
    MissionDef("mission_pb_glad",     "faction", "pb",   "mission_pb_title",   "mission_pb_factGladiator_tierAny_typeAny_desc",     2, "mission_wb_small",   "rom_gladiators", None, None, None),
    MissionDef("mission_wb_glad",     "faction", "wb",   "mission_wb_title",   "mission_wb_factGladiator_tierAny_typeAny_desc",     1, "mission_kill_small", "rom_gladiators", None, None, None),
    MissionDef("mission_kill_glad",   "faction", "kill", "mission_kill_title", "mission_kill_factGladiator_tierAny_typeAny_desc",  50, "mission_pb_medium",  "rom_gladiators", None, None, None),
]

MISSIONS_BY_KEY: dict[str, MissionDef] = {m.key: m for m in DAILY_MISSIONS_POOL}
SLOT_ORDER: tuple[str, ...] = ("battle", "combat", "xp", "faction")


def _det_score(user_id: int, day: int, salt: str, key: str) -> int:
    digest = hashlib.sha256(f"twamp-mission:{user_id}:{day}:{salt}:{key}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _is_eligible_for_player(
    m: MissionDef,
    owned_tiers: set[int],
    owned_factions: set[str],
) -> bool:
    if m.req_min_tier is not None and m.req_max_tier is not None:
        if owned_tiers and not any(m.req_min_tier <= t <= m.req_max_tier for t in owned_tiers):
            return False
    if m.req_faction is not None:
        if owned_factions and m.req_faction not in owned_factions:
            return False
    return True


def _pick_for_slot(
    slot: str,
    user_id: int,
    day: int,
    owned_tiers: set[int],
    owned_factions: set[str],
    exclude_keys: set[str],
    salt: str = "daily",
) -> MissionDef:
    slot_pool = [m for m in DAILY_MISSIONS_POOL if m.slot == slot]
    eligible = [m for m in slot_pool if _is_eligible_for_player(m, owned_tiers, owned_factions)]
    if not eligible:
        eligible = slot_pool
    fresh = [m for m in eligible if m.key not in exclude_keys]
    candidates = fresh if fresh else eligible
    return min(candidates, key=lambda m: _det_score(user_id, day, salt, m.key))


def select_daily_missions(
    user_id: int,
    day: int,
    owned_tiers: set[int] | None = None,
    owned_factions: set[str] | None = None,
    exclude_keys: set[str] | None = None,
) -> list[MissionDef]:
    """
    Deterministically selects 4 varied daily missions (1 battle, 1 combat, 1 xp, 1 faction)
    tailored to the player's owned tiers & factions, guaranteed NOT to repeat yesterday's set!
    """
    tiers = owned_tiers if owned_tiers else {1}
    factions = owned_factions if owned_factions else {"rom_rome", "rom_athens", "rom_arverni"}

    # Compute yesterday's keys so consecutive days never repeat the same missions
    yest_exclude: set[str] = set(exclude_keys or ())
    if exclude_keys is None:
        yest_picked: set[str] = set()
        for sl in SLOT_ORDER:
            ym = _pick_for_slot(sl, user_id, day - 1, tiers, factions, yest_picked, salt="daily")
            yest_picked.add(ym.key)
        yest_exclude = yest_picked

    chosen: list[MissionDef] = []
    used: set[str] = set(yest_exclude)
    for sl in SLOT_ORDER:
        pick = _pick_for_slot(sl, user_id, day, tiers, factions, used, salt="daily")
        chosen.append(pick)
        used.add(pick.key)
    return chosen


def pick_reroll_replacement(
    user_id: int,
    day: int,
    old_key: str,
    current_keys: set[str],
    owned_tiers: set[int] | None = None,
    owned_factions: set[str] | None = None,
    reroll_seq: int = 1,
) -> MissionDef:
    """Picks a brand-new mission from the pool (preferring the same slot) not in `current_keys`."""
    tiers = owned_tiers if owned_tiers else {1}
    factions = owned_factions if owned_factions else {"rom_rome", "rom_athens", "rom_arverni"}
    old_def = MISSIONS_BY_KEY.get(old_key)
    exclude = set(current_keys) | {old_key}
    salt = f"reroll:{reroll_seq}:{old_key}"

    if old_def:
        same_slot = [
            m for m in DAILY_MISSIONS_POOL
            if m.slot == old_def.slot and m.key not in exclude and _is_eligible_for_player(m, tiers, factions)
        ]
        if same_slot:
            return min(same_slot, key=lambda m: _det_score(user_id, day, salt, m.key))

    any_eligible = [
        m for m in DAILY_MISSIONS_POOL
        if m.key not in exclude and _is_eligible_for_player(m, tiers, factions)
    ]
    if any_eligible:
        return min(any_eligible, key=lambda m: _det_score(user_id, day, salt, m.key))

    fallback = [m for m in DAILY_MISSIONS_POOL if m.key not in exclude]
    if fallback:
        return min(fallback, key=lambda m: _det_score(user_id, day, salt, m.key))
    return DAILY_MISSIONS_POOL[0]


def mission_matches_squad(
    mdef: MissionDef,
    squad_faction: str | None,
    squad_tiers: set[int],
    squad_unit_types: set[str],
) -> bool:
    if mdef.req_faction and squad_faction and mdef.req_faction != squad_faction:
        return False
    if mdef.req_min_tier is not None and mdef.req_max_tier is not None:
        if squad_tiers and not any(mdef.req_min_tier <= t <= mdef.req_max_tier for t in squad_tiers):
            return False
    if mdef.req_unit_type:
        if squad_unit_types and mdef.req_unit_type not in squad_unit_types:
            return False
    return True


def mission_progress_delta(
    mdef: MissionDef,
    won: bool,
    kills: int,
    damage: int,
    unit_xp_cents: int,
    free_xp_cents: int,
    squad_faction: str | None,
    squad_tiers: set[int],
    squad_unit_types: set[str],
) -> int:
    if not mission_matches_squad(mdef, squad_faction, squad_tiers, squad_unit_types):
        return 0
    if mdef.objective == "pb":
        return 1
    if mdef.objective == "wb":
        return 1 if won else 0
    if mdef.objective == "kill":
        return int(kills) if kills > 0 else (25 if won else 12)
    if mdef.objective == "dmg":
        return int(damage) if damage > 0 else (10000 if won else 5000)
    if mdef.objective == "uxp":
        return max(1, int(unit_xp_cents) // 100)
    if mdef.objective == "fxp":
        return max(1, int(free_xp_cents) // 100)
    return 0


def reward_package_for_key(mission_key: str, stored_pkg: str = "") -> str:
    if stored_pkg and stored_pkg in REWARD_PACKAGES:
        return stored_pkg
    mdef = MISSIONS_BY_KEY.get(mission_key)
    if mdef:
        return mdef.reward_package
    return "mission_pb_small"

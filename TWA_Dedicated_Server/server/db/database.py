"""
Total War: Arena — SQLite Account, Session, Profile & Progression Engine (`server/db/database.py`)

Key guarantees:
  1. All 64-bit unsigned `item_id`, `id`, and `parent_id` values (`0 .. 2^64-1`) are stored as `TEXT`
     in SQLite and serialized as exact integers in JSON (avoiding SQLite signed INT64 overflow!).
  2. Starter accounts receive:
     - Starter economy from `server_config.json` (`silver_cents`, `gold_cents`, `free_xp_cents`)
     - Player Level 1 (`arena_player_levels`), Default Portrait (`default_portrait` numeric UID!),
       Default Frontend Scene (`roman_forum` / starter scenes), all live portraits unlocked
     - All starter commanders (`fxp_cost == 0`: `rom_germanicus`, `gre_cynane`, `bar_arminius`,
       `car_hasdrubal`, `chi_guan_yu`) + 1 starter commander for Gladiators & Persia so all 7 factions
       are playable out of the box while remaining 18 commanders are unlockable via Free XP / Gold!
     - Each owned commander gets:
       * Root `cat 2` commander record (`parent_id = 0`)
       * Child `cat 12` Tier 1 UID (`parent_id = cmd_inst_id`) -> sets `[commander + 0x68] = 1`
       * Child `cat 17` Default Skin UID (`parent_id = cmd_inst_id`) -> sets `[commander + 0xcc]` (prevents `0x00900d10` crash!)
       * Child `cat 6` Tier 1 Base Ability Level UIDs (`parent_id = cmd_inst_id`)
       * Child `cat 0` `commander_xp_cents` & `commander_talent_points` (`parent_id = cmd_inst_id`)
       * 3 Equipped Starting Squad Units (`cat 3` `uid1` with `parent_id = cmd_inst_id`, `quantity = 1`)
         plus their equipped starter equipments (`cat 5`), `uid2` (`cat 4`), and unit abilities (`cat 19`)!
     - Root owned & unlocked Tier 1 units (`cat 3` `uid1` with `parent_id = 0`, `quantity = 1`)
       with starter equipments (`cat 5` & `cat 9`) and `unit_xp_cents` (`cat 0`)!
  3. Transactional `/event/` Purchase Option processor (`apply_events`) supporting:
     - Buying commanders (`purchase_<cmd>_free_xp_cents` / `gold_cents`) -> auto-provisions Tier 1, skin, abilities & 3-unit starting squad!
     - Unlocking & buying units (`unlock_<unit>_unit_xp_cents` / `free_xp_cents`, `purchase_<unit>_silver_cents` / `gold_cents`)
     - Equipping & unequipping units in 3-slot commander squads (`equip_<cmd>_<unit>`, `unequip_<cmd>_<unit>`)
     - Unlocking, buying, equipping & unequipping unit equipment (`purchase_<tk>_<uk>_*`, `equip_<uk>_<ek>`, `unequip_<uk>_<ek>`)
     - Commander Tier upgrades (`tier_<t>_<cmd>_cxp`), Talent Point claims (`claim_tier_<t>_<cmd>_talent_points`),
       and Ability Level unlocks (`unlock_ability_<ab>_<lvl>`)
     - Buying/restocking consumables (`purchase_consumable_*`, `restock_consumable`), skins, scenes, colour packs, portraits, and currency conversions!
"""

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from typing import Any

from server.config import DB_PATH, get_catalog_meta, load_server_config
from server.shop_runtime import get_runtime_po_action

_DB_LOCK = threading.RLock()


def _hash_password(password: str, salt: str | None = None) -> str:
    if not salt:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"{salt}${dk.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    if "$" not in stored:
        return hashlib.sha256(password.encode("utf-8")).hexdigest() == stored
    salt, hex_dk = stored.split("$", 1)
    return _hash_password(password, salt) == f"{salt}${hex_dk}"


class ArenaDatabase:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self):
        with _DB_LOCK, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    last_login INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    refresh_token TEXT UNIQUE NOT NULL,
                    user_id INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS profiles (
                    user_id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    saved INTEGER NOT NULL DEFAULT 1,
                    next_rec_id INTEGER NOT NULL DEFAULT 1000,
                    properties_json TEXT NOT NULL DEFAULT '{}',
                    queue_modes_json TEXT NOT NULL DEFAULT '["territory","annihilation"]',
                    preferred_map TEXT NOT NULL DEFAULT 'random',
                    preferred_maps_json TEXT NOT NULL DEFAULT '[]',
                    onboarding_seen INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS profile_records (
                    user_id INTEGER NOT NULL,
                    rec_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    parent_id TEXT NOT NULL DEFAULT '0',
                    quantity INTEGER NOT NULL DEFAULT 1,
                    data_json TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (user_id, rec_id)
                );

                CREATE INDEX IF NOT EXISTS idx_prof_rec_user_parent
                    ON profile_records(user_id, parent_id);
                CREATE INDEX IF NOT EXISTS idx_prof_rec_user_item
                    ON profile_records(user_id, item_id);

                CREATE TABLE IF NOT EXISTS friends (
                    user_id INTEGER NOT NULL,
                    friend_id INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'both',
                    PRIMARY KEY (user_id, friend_id)
                );

                CREATE TABLE IF NOT EXISTS player_stats (
                    user_id INTEGER PRIMARY KEY,
                    battles INTEGER NOT NULL DEFAULT 0,
                    wins INTEGER NOT NULL DEFAULT 0,
                    losses INTEGER NOT NULL DEFAULT 0,
                    total_kills INTEGER NOT NULL DEFAULT 0,
                    total_score INTEGER NOT NULL DEFAULT 0,
                    mmr INTEGER NOT NULL DEFAULT 1000,
                    updated_at INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS daily_missions (
                    user_id INTEGER NOT NULL,
                    mission_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    progress INTEGER NOT NULL DEFAULT 0,
                    target INTEGER NOT NULL DEFAULT 1,
                    claimed INTEGER NOT NULL DEFAULT 0,
                    reward_silver INTEGER NOT NULL DEFAULT 50000,
                    reward_fxp INTEGER NOT NULL DEFAULT 2500,
                    reset_day INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, mission_key)
                );

                CREATE TABLE IF NOT EXISTS replays (
                    battle_id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    map_name TEXT NOT NULL DEFAULT 'rubicon_territory',
                    mode TEXT NOT NULL DEFAULT 'territory',
                    commander_key TEXT NOT NULL DEFAULT 'rom_germanicus',
                    won INTEGER NOT NULL DEFAULT 0,
                    duration_s INTEGER NOT NULL DEFAULT 0,
                    is_favourite INTEGER NOT NULL DEFAULT 0,
                    header_json TEXT NOT NULL DEFAULT '{}',
                    created_at INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS promo_codes (
                    code TEXT PRIMARY KEY COLLATE NOCASE,
                    description TEXT NOT NULL DEFAULT '',
                    gold INTEGER NOT NULL DEFAULT 0,
                    silver INTEGER NOT NULL DEFAULT 0,
                    free_xp INTEGER NOT NULL DEFAULT 0,
                    vip_days INTEGER NOT NULL DEFAULT 0,
                    max_uses INTEGER NOT NULL DEFAULT 1,
                    used_count INTEGER NOT NULL DEFAULT 0,
                    expires_at INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS promo_redemptions (
                    code TEXT NOT NULL COLLATE NOCASE,
                    user_id INTEGER NOT NULL,
                    redeemed_at INTEGER NOT NULL,
                    PRIMARY KEY (code, user_id)
                );

                CREATE TABLE IF NOT EXISTS donations (
                    tx_id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    username TEXT NOT NULL DEFAULT '',
                    provider TEXT NOT NULL DEFAULT 'manual',
                    product_id TEXT NOT NULL DEFAULT '',
                    amount_money REAL NOT NULL DEFAULT 0,
                    currency TEXT NOT NULL DEFAULT 'RUB',
                    gold INTEGER NOT NULL DEFAULT 0,
                    silver INTEGER NOT NULL DEFAULT 0,
                    free_xp INTEGER NOT NULL DEFAULT 0,
                    vip_days INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'completed',
                    created_at INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_donations_user
                    ON donations(user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS admin_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL DEFAULT '',
                    details_json TEXT NOT NULL DEFAULT '{}',
                    ip TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_audit_created
                    ON admin_audit_log(created_at DESC);

                CREATE TABLE IF NOT EXISTS server_news (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    url TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS battle_results (
                    battle_key TEXT NOT NULL,
                    user_id INTEGER NOT NULL DEFAULT 0,
                    battle_id TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY (battle_key, user_id)
                );

                CREATE INDEX IF NOT EXISTS idx_battle_results_user
                    ON battle_results(user_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_battle_results_created
                    ON battle_results(created_at DESC);
                """
            )
            # Safe schema migrations for existing DBs
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()}
            if "onboarding_seen" not in cols:
                conn.execute("ALTER TABLE profiles ADD COLUMN onboarding_seen INTEGER NOT NULL DEFAULT 0")
            if "preferred_map" not in cols:
                conn.execute("ALTER TABLE profiles ADD COLUMN preferred_map TEXT NOT NULL DEFAULT 'random'")
            if "preferred_maps_json" not in cols:
                conn.execute("ALTER TABLE profiles ADD COLUMN preferred_maps_json TEXT NOT NULL DEFAULT '[]'")
            if "mission_reroll_day" not in cols:
                conn.execute("ALTER TABLE profiles ADD COLUMN mission_reroll_day INTEGER NOT NULL DEFAULT 0")
            if "mission_rerolls_used" not in cols:
                conn.execute("ALTER TABLE profiles ADD COLUMN mission_rerolls_used INTEGER NOT NULL DEFAULT 0")
            dm_cols = {r["name"] for r in conn.execute("PRAGMA table_info(daily_missions)").fetchall()}
            if "reward_package" not in dm_cols:
                conn.execute("ALTER TABLE daily_missions ADD COLUMN reward_package TEXT NOT NULL DEFAULT ''")
            acc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)").fetchall()}
            if "is_banned" not in acc_cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN is_banned INTEGER NOT NULL DEFAULT 0")
            if "ban_reason" not in acc_cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN ban_reason TEXT NOT NULL DEFAULT ''")
            if "ban_until" not in acc_cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN ban_until INTEGER NOT NULL DEFAULT 0")
            if "role" not in acc_cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN role TEXT NOT NULL DEFAULT 'player'")
            if "admin_notes" not in acc_cols:
                conn.execute("ALTER TABLE accounts ADD COLUMN admin_notes TEXT NOT NULL DEFAULT ''")
            # Ensure sqlite_sequence starts user_id >= 10001 for clean numeric JIDs
            cur = conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()
            if cur["c"] == 0:
                conn.execute(
                    "INSERT OR IGNORE INTO sqlite_sequence(name, seq) VALUES ('accounts', 10000)"
                )

    # ------------------------------------------------------------------
    # Account & Auth Management
    # ------------------------------------------------------------------
    def register_account(self, username: str, password: str) -> dict[str, Any]:
        username = username.strip()
        if len(username) < 3 or len(username) > 28:
            raise ValueError("Имя аккаунта должно быть от 3 до 28 символов.")
        if len(password) < 3:
            raise ValueError("Пароль должен быть не короче 3 символов.")

        now = int(time.time())
        pw_hash = _hash_password(password)
        with _DB_LOCK, self._connect() as conn:
            existing = conn.execute(
                "SELECT user_id FROM accounts WHERE username = ?", (username,)
            ).fetchone()
            if existing:
                raise ValueError("Аккаунт с таким именем уже существует.")

            cur = conn.execute(
                """
                INSERT INTO accounts (username, password_hash, display_name, created_at, last_login)
                VALUES (?, ?, ?, ?, ?)
                """,
                (username, pw_hash, username, now, now),
            )
            user_id = int(cur.lastrowid)
            self._provision_starter_profile(conn, user_id, username)
            session = self._create_session_in_tx(conn, user_id)
            return {
                "user_id": str(user_id),
                "username": username,
                "display_name": username,
                **session,
            }

    def login_account(self, username: str, password: str) -> dict[str, Any]:
        username = username.strip()
        now = int(time.time())
        with _DB_LOCK, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM accounts WHERE username = ?", (username,)
            ).fetchone()
            if not row or not _verify_password(password, row["password_hash"]):
                raise ValueError("Неверный логин или пароль.")

            user_id = int(row["user_id"])
            if int(row["is_banned"] or 0):
                ban_until = int(row["ban_until"] or 0)
                if ban_until > 0 and now >= ban_until:
                    conn.execute(
                        "UPDATE accounts SET is_banned = 0, ban_reason = '', ban_until = 0 WHERE user_id = ?",
                        (user_id,),
                    )
                else:
                    reason = str(row["ban_reason"] or "Нарушение правил сервера")
                    until_str = (
                        f" до {time.strftime('%Y-%m-%d %H:%M', time.localtime(ban_until))}"
                        if ban_until > 0
                        else " (навсегда)"
                    )
                    raise ValueError(f"Аккаунт заблокирован{until_str}: {reason}")
            conn.execute("UPDATE accounts SET last_login = ? WHERE user_id = ?", (now, user_id))
            # Ensure profile exists & is healthy
            prof = conn.execute("SELECT user_id FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
            if not prof:
                self._provision_starter_profile(conn, user_id, row["display_name"])
            else:
                self._heal_profile_if_needed(conn, user_id, row["display_name"])
            session = self._create_session_in_tx(conn, user_id)
            return {
                "user_id": str(user_id),
                "username": row["username"],
                "display_name": row["display_name"],
                **session,
            }

    def _create_session_in_tx(self, conn: sqlite3.Connection, user_id: int) -> dict[str, str]:
        now = int(time.time())
        raw_tok = secrets.token_hex(16)
        # Keep session_token cleanly formatted (`<user_id>_<hex>`) so both `<uid>:<tok>` and `<tok>` resolve instantly
        token = f"twa_{user_id}_{raw_tok}"
        refresh = f"ref_{user_id}_{secrets.token_hex(16)}"
        conn.execute(
            """
            INSERT INTO sessions (token, refresh_token, user_id, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (token, refresh, user_id, now, now + 86400 * 30),
        )
        return {"session_token": token, "refresh_token": refresh}

    def resolve_token(self, raw_token: str | None) -> dict[str, Any] | None:
        if not raw_token:
            return None
        tok = raw_token.strip().strip('"')
        # Handle `+auth <uid>:<token>` or `Bearer <token>`
        if tok.lower().startswith("bearer "):
            tok = tok[7:].strip()
        uid_hint = None
        if ":" in tok:
            left, right = tok.split(":", 1)
            if left.isdigit():
                uid_hint = int(left)
                tok = right

        with _DB_LOCK, self._connect() as conn:
            row = conn.execute(
                """
                SELECT s.token, s.refresh_token, a.user_id, a.username, a.display_name,
                       a.is_banned, a.ban_reason, a.ban_until, a.role
                FROM sessions s
                JOIN accounts a ON a.user_id = s.user_id
                WHERE s.token = ? OR s.refresh_token = ?
                """,
                (tok, tok),
            ).fetchone()
            if row:
                if int(row["is_banned"] or 0):
                    bu = int(row["ban_until"] or 0)
                    if bu > 0 and int(time.time()) >= bu:
                        conn.execute(
                            "UPDATE accounts SET is_banned = 0, ban_reason = '', ban_until = 0 WHERE user_id = ?",
                            (int(row["user_id"]),),
                        )
                    else:
                        return None
                self._heal_profile_if_needed(conn, int(row["user_id"]), row["display_name"])
                return dict(row)

            # Fallback if token carries `twa_<uid>_...` or `uid_hint`
            if uid_hint is None and tok.startswith("twa_"):
                parts = tok.split("_")
                if len(parts) >= 3 and parts[1].isdigit():
                    uid_hint = int(parts[1])

            if uid_hint is not None:
                arow = conn.execute(
                    "SELECT user_id, username, display_name, is_banned, ban_until, role FROM accounts WHERE user_id = ?",
                    (uid_hint,),
                ).fetchone()
                if arow:
                    if int(arow["is_banned"] or 0):
                        bu = int(arow["ban_until"] or 0)
                        if bu > 0 and int(time.time()) >= bu:
                            conn.execute(
                                "UPDATE accounts SET is_banned = 0, ban_reason = '', ban_until = 0 WHERE user_id = ?",
                                (int(arow["user_id"]),),
                            )
                        else:
                            return None
                    self._heal_profile_if_needed(conn, int(arow["user_id"]), arow["display_name"])
                    return {
                        "token": tok,
                        "refresh_token": f"{tok}_refresh",
                        "user_id": int(arow["user_id"]),
                        "username": arow["username"],
                        "display_name": arow["display_name"],
                        "role": arow["role"],
                    }

            # Fallback for legacy `token_local_arena_10001`: auto-create/return default local account 10001
            if "local_arena" in tok or tok.isdigit():
                arow = conn.execute("SELECT * FROM accounts ORDER BY user_id ASC LIMIT 1").fetchone()
                if not arow:
                    conn.execute(
                        "INSERT INTO accounts (user_id, username, password_hash, display_name, created_at, last_login) VALUES (10001, 'Commander', ?, 'Commander', ?, ?)",
                        (_hash_password("arena"), int(time.time()), int(time.time())),
                    )
                    self._provision_starter_profile(conn, 10001, "Commander")
                    arow = conn.execute("SELECT * FROM accounts WHERE user_id = 10001").fetchone()
                sess = self._create_session_in_tx(conn, int(arow["user_id"]))
                return {
                    "token": sess["session_token"],
                    "refresh_token": sess["refresh_token"],
                    "user_id": int(arow["user_id"]),
                    "username": arow["username"],
                    "display_name": arow["display_name"],
                }
        return None

    def get_account_by_id(self, user_id: int | str) -> dict[str, Any] | None:
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return None
        with _DB_LOCK, self._connect() as conn:
            row = conn.execute(
                "SELECT user_id, username, display_name FROM accounts WHERE user_id = ?", (uid,)
            ).fetchone()
            return dict(row) if row else None

    def get_account_by_name(self, name: str) -> dict[str, Any] | None:
        clean = name.split("#")[0].strip()
        with _DB_LOCK, self._connect() as conn:
            row = conn.execute(
                "SELECT user_id, username, display_name FROM accounts WHERE username = ? OR display_name = ?",
                (clean, clean),
            ).fetchone()
            return dict(row) if row else None

    def search_accounts(self, query: str, limit: int = 25) -> list[dict[str, Any]]:
        clean = str(query or "").split("#")[0].strip()
        with _DB_LOCK, self._connect() as conn:
            if not clean:
                rows = conn.execute(
                    "SELECT user_id, username, display_name FROM accounts ORDER BY last_login DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                like = f"%{clean}%"
                rows = conn.execute(
                    """
                    SELECT user_id, username, display_name FROM accounts
                    WHERE username LIKE ? OR display_name LIKE ? OR CAST(user_id AS TEXT) = ?
                    ORDER BY CASE WHEN LOWER(username) = LOWER(?) THEN 0 ELSE 1 END, last_login DESC
                    LIMIT ?
                    """,
                    (like, like, clean, clean, limit),
                ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Starter Profile Provisioning & Self-Healing
    # ------------------------------------------------------------------
    def _alloc_id(self, state: dict) -> str:
        rid = state["next_id"]
        state["next_id"] += 1
        return str(rid)

    def _add_rec(
        self,
        records: list[tuple],
        user_id: int,
        state: dict,
        item_id: str | int,
        parent_id: str | int = "0",
        quantity: int = 1,
        data_json: str = "",
    ) -> str:
        now = state["now"]
        rid = self._alloc_id(state)
        records.append(
            (user_id, rid, str(item_id), str(parent_id), int(quantity), data_json, now, now)
        )
        return rid

    def _provision_unit_owned_in_list(
        self,
        records: list[tuple],
        user_id: int,
        state: dict,
        meta: dict,
        ukey: str,
        initial_uxp: int = 50000,
    ) -> str | None:
        uinfo = meta["units"].get(ukey)
        if not uinfo:
            return None
        currencies = meta["currencies"]
        # Root owned unit (`cat 3` `uid1` with `parent_id = 0`)
        u_rec_id = self._add_rec(records, user_id, state, uinfo["uid1"], "0", 1)
        # Unit XP child (`cat 0`)
        self._add_rec(records, user_id, state, currencies["unit_xp_cents"], u_rec_id, initial_uxp)
        # Starter equipment tree nodes (`cat 5`) & equipment items (`cat 9`):
        #   - Root (`parent_id = 0`) populates `[profile + 0xf8]` (cat 5 owned) & `[profile + 0x110]` (cat 9 unlocked)
        #   - Child (`parent_id = u_rec_id`) marks starter cat 5 equipment equipped on the unit!
        root_seen = state.setdefault("root_items_seen", set())
        for eq in uinfo.get("starter_equipments", []):
            if eq.get("uid") and eq["uid"] != "0":
                if eq["uid"] not in root_seen:
                    root_seen.add(eq["uid"])
                    self._add_rec(records, user_id, state, eq["uid"], "0", 1)
                self._add_rec(records, user_id, state, eq["uid"], u_rec_id, 1)
            if eq.get("eq_uid") and eq["eq_uid"] != "0":
                if eq["eq_uid"] not in root_seen:
                    root_seen.add(eq["eq_uid"])
                    self._add_rec(records, user_id, state, eq["eq_uid"], "0", 1)
        return u_rec_id

    def _provision_equipped_squad_unit_in_list(
        self,
        records: list[tuple],
        user_id: int,
        state: dict,
        meta: dict,
        cmd_rec_id: str,
        ukey: str,
        slot_idx: int,
    ) -> str | None:
        uinfo = meta["units"].get(ukey)
        if not uinfo:
            return None
        # Squad unit record (`cat 3` `uid1` with `parent_id = cmd_rec_id`, `quantity = 1`)
        sq_rec_id = self._add_rec(
            records,
            user_id,
            state,
            uinfo["uid1"],
            cmd_rec_id,
            1,
            json.dumps({"slot": slot_idx}),
        )
        # Secondary unit tree ID (`cat 4` `uid2`) — QUANTITY IS UNIT HEADCOUNT (`max_strength`, read by `0x10bece5a` -> `F2pUnit::set_strength`)!
        max_str = int(uinfo.get("max_strength", 100))
        if uinfo.get("uid2") and uinfo["uid2"] != "0":
            self._add_rec(records, user_id, state, uinfo["uid2"], sq_rec_id, max_str)
        # Equipped starter equipment tree nodes (`cat 5`)
        for eq in uinfo.get("starter_equipments", []):
            if eq.get("uid") and eq["uid"] != "0":
                self._add_rec(records, user_id, state, eq["uid"], sq_rec_id, 1)
        # Default unit abilities (`cat 19` & `cat 20`)
        for ab_uid in uinfo.get("unit_ability_uids", []):
            self._add_rec(records, user_id, state, ab_uid, sq_rec_id, 1)
        for dep_uid in uinfo.get("deployable_uids", []):
            self._add_rec(records, user_id, state, dep_uid, sq_rec_id, 1)
        return sq_rec_id

    def _provision_commander_in_list(
        self,
        records: list[tuple],
        user_id: int,
        state: dict,
        meta: dict,
        ckey: str,
        owned_unit_keys: set[str],
    ) -> str | None:
        cinfo = meta["commanders"].get(ckey)
        if not cinfo:
            return None
        currencies = meta["currencies"]
        # 1. Root commander record (`cat 2`, `parent_id = 0`)
        cmd_rec_id = self._add_rec(records, user_id, state, cinfo["uid"], "0", 1)

        # 2. Tier 1 UID (`cat 12`) -> sets `[commander + 0x68] = 1`
        if cinfo.get("tier1_uid") and cinfo["tier1_uid"] != "0":
            self._add_rec(records, user_id, state, cinfo["tier1_uid"], cmd_rec_id, 1)

        # 3. Default Skin (`cat 17`) -> sets `[commander + 0xcc]` (prevents NULL skin crash!)
        if cinfo.get("default_skin_uid") and cinfo["default_skin_uid"] != "0":
            # Also add root owned skin (`parent_id = 0`) AND equipped child skin (`parent_id = cmd_rec_id`)!
            self._add_rec(records, user_id, state, cinfo["default_skin_uid"], "0", 1)
            self._add_rec(records, user_id, state, cinfo["default_skin_uid"], cmd_rec_id, 1)

        # 4. Tier 1 Base Ability Levels (`cat 6`)
        for ab_lvl_uid in cinfo.get("tier1_ability_level_uids", []):
            self._add_rec(records, user_id, state, ab_lvl_uid, cmd_rec_id, 1)

        # 5. Commander XP (`cat 0` child) & Per-Commander Talent Points (`arena_commander_talent_points` ROOT item!)
        # `0x10dcd517` + `0x10c4c2d0` look up `cinfo["tp_uid"]` in `[profile + 0x1e8]` (root items `parent_id = 0`)!
        self._add_rec(records, user_id, state, currencies["commander_xp_cents"], cmd_rec_id, 0)
        tp_t1 = int(cinfo.get("tp_by_tier", {}).get("1", 0))
        if cinfo.get("tp_uid") and str(cinfo["tp_uid"]) != "0" and tp_t1 > 0:
            self._add_rec(records, user_id, state, cinfo["tp_uid"], "0", tp_t1)

        # 6. Ensure starting squad units are owned at root (`parent_id = 0`) & equipped in 3 slots!
        squad_units = cinfo.get("starting_units", [])[:3]
        for slot_i, ukey in enumerate(squad_units):
            if ukey not in owned_unit_keys:
                if self._provision_unit_owned_in_list(records, user_id, state, meta, ukey) is not None:
                    owned_unit_keys.add(ukey)
            self._provision_equipped_squad_unit_in_list(
                records, user_id, state, meta, cmd_rec_id, ukey, slot_i
            )

        return cmd_rec_id

    def _provision_starter_profile(self, conn: sqlite3.Connection, user_id: int, display_name: str):
        meta = get_catalog_meta()
        cfg = load_server_config()
        econ = cfg.get("starter_economy", {})
        currencies = meta["currencies"]

        state = {"next_id": 1000, "now": int(time.time())}
        records: list[tuple] = []

        # 1. Global Currencies (`parent_id = 0`)
        # `premium_one_minute` quantity is compared by `game.dll` (`0x10d69a5a`) against
        # `time(NULL) * 1000 + server_time_offset_ms` — i.e. exact Unix expiry timestamp in milliseconds!
        now_ms = int(time.time() * 1000)
        vip_days = int(econ.get("vip_days", 7))
        vip_expiry_ms = (now_ms + vip_days * 86400 * 1000) if vip_days > 0 else 0

        self._add_rec(records, user_id, state, currencies["silver_cents"], "0", int(econ.get("silver_cents", 25000000)))
        self._add_rec(records, user_id, state, currencies["gold_cents"], "0", int(econ.get("gold_cents", 2500000)))
        self._add_rec(records, user_id, state, currencies["free_xp_cents"], "0", int(econ.get("free_xp_cents", 5000000)))
        self._add_rec(records, user_id, state, currencies["player_level_cents"], "0", 100)
        self._add_rec(records, user_id, state, currencies["ftue_missions_completed"], "0", 10)
        if vip_expiry_ms > 0:
            self._add_rec(records, user_id, state, currencies["premium_one_minute"], "0", vip_expiry_ms)

        # 2. Player Level 1 (`cat 15`), Default Portrait + Live Portraits (`cat 22`), Default Scenes (`cat 16`)
        self._add_rec(records, user_id, state, meta["player_level_1_uid"], "0", 1)
        default_portrait_rec_id = ""
        first_portrait_rec_id = ""
        for p in meta.get("portraits", []):
            if p.get("status") == "live":
                prid = self._add_rec(records, user_id, state, p["uid"], "0", 1)
                if not first_portrait_rec_id:
                    first_portrait_rec_id = prid
                if str(p["uid"]) == str(meta["default_portrait_uid"]):
                    default_portrait_rec_id = prid
        if not default_portrait_rec_id:
            default_portrait_rec_id = first_portrait_rec_id
        for sc in meta.get("scenes", []):
            if sc.get("is_default") or sc.get("key") in ("roman_forum", "forest", "hotgates"):
                self._add_rec(records, user_id, state, sc["uid"], "0", 1)

        # 3. Unlock all Tier 1 live units across all 7 factions so every faction's tech tree root is ready!
        owned_unit_keys: set[str] = set()
        for ukey, uinfo in meta["units"].items():
            if int(uinfo.get("tier", 0)) == 1:
                if self._provision_unit_owned_in_list(records, user_id, state, meta, ukey) is not None:
                    owned_unit_keys.add(ukey)

        # 4. Provision Starter Commanders (`is_starter == True`: Germanicus, Cynane, Arminius, Hasdrubal, Guan Yu)
        starter_cmds = [ck for ck, ci in meta["commanders"].items() if ci.get("is_starter")]
        # Ensure rom_germanicus is provisioned first as default selected commander
        starter_cmds.sort(key=lambda k: (0 if k == "rom_germanicus" else 1, k))
        for ckey in starter_cmds:
            self._provision_commander_in_list(records, user_id, state, meta, ckey, owned_unit_keys)

        # 5. Profile Properties (`active_title` is the owned portrait's numeric `item_id` UID, e.g. 9000000000000001002!)
        props = {
            "selected_commander": "rom_germanicus",
            "selected_faction": "rom_rome",
            "active_title": str(meta["default_portrait_uid"]),
            "active_scene": "roman_forum",
            "ftue_complete": "true",
            "tutorial_completed": "true",
        }

        conn.execute("DELETE FROM profile_records WHERE user_id = ?", (user_id,))
        conn.execute(
            """
            INSERT OR REPLACE INTO profiles (user_id, name, saved, next_rec_id, properties_json, queue_modes_json, onboarding_seen)
            VALUES (?, ?, ?, ?, ?, '["territory","annihilation"]', 0)
            """,
            (user_id, display_name, now_ms, state["next_id"], json.dumps(props)),
        )
        conn.execute(
            "INSERT OR IGNORE INTO player_stats (user_id, updated_at) VALUES (?, ?)",
            (user_id, state["now"]),
        )
        conn.executemany(
            """
            INSERT INTO profile_records (user_id, rec_id, item_id, parent_id, quantity, data_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            records,
        )

    def _heal_profile_if_needed(self, conn: sqlite3.Connection, user_id: int, display_name: str):
        """
        Automatically migrates/repairs broken profiles from older server versions
        (e.g. profiles containing placeholder commanders, non-numeric `active_title`, or missing skins/tier UIDs).
        """
        meta = get_catalog_meta()
        prof = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
        if not prof:
            self._provision_starter_profile(conn, user_id, display_name)
            return

        props = json.loads(prof["properties_json"] or "{}")
        valid_portrait_uids = {str(p["uid"]) for p in meta.get("portraits", [])}
        # Verify Germanicus commander record exists; re-provision only if profile is truly corrupt/empty
        germ_uid = str(meta["commanders"]["rom_germanicus"]["uid"])
        has_germ = conn.execute(
            "SELECT 1 FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0'",
            (user_id, germ_uid),
        ).fetchone()
        if not has_germ:
            self._provision_starter_profile(conn, user_id, display_name)
            return

        # Normalize `active_title` to a valid owned portrait `item_id` UID (what `0x10bf5ba0` sends and `0x10d8cf1f` compares!)
        cur_at = str(props.get("active_title") or "")
        if cur_at not in valid_portrait_uids:
            resolved_uid = None
            if cur_at.isdigit():
                ar = conn.execute(
                    "SELECT item_id FROM profile_records WHERE user_id = ? AND rec_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                    (user_id, cur_at),
                ).fetchone()
                if ar and str(ar["item_id"]) in valid_portrait_uids:
                    resolved_uid = str(ar["item_id"])
            props["active_title"] = resolved_uid or str(meta["default_portrait_uid"])
            conn.execute(
                "UPDATE profiles SET properties_json = ?, saved = MAX(saved + 1, ?) WHERE user_id = ?",
                (json.dumps(props), int(time.time() * 1000), user_id),
            )

        # Auto-heal legacy squad unit strength (`cat 4` `uid2` records created with quantity=1 instead of `max_strength`)!
        uid2_max = {
            str(u["uid2"]): int(u.get("max_strength", 100))
            for u in meta["units"].values()
            if u.get("uid2") and u["uid2"] != "0"
        }
        if uid2_max:
            low_rows = conn.execute(
                "SELECT rec_id, item_id, quantity FROM profile_records WHERE user_id = ? AND parent_id != '0' AND quantity = 1",
                (user_id,),
            ).fetchall()
            healed = False
            for lr in low_rows:
                target_str = uid2_max.get(str(lr["item_id"]))
                if target_str and target_str > 1:
                    conn.execute(
                        "UPDATE profile_records SET quantity = ? WHERE user_id = ? AND rec_id = ?",
                        (target_str, user_id, lr["rec_id"]),
                    )
                    healed = True
            if healed:
                conn.execute("UPDATE profiles SET saved = saved + 1 WHERE user_id = ?", (user_id,))

        # Auto-heal legacy `premium_one_minute` (small values like `43200` from old schema -> Unix expiry in ms!)
        prem_id = meta["currencies"].get("premium_one_minute")
        if prem_id:
            prow = conn.execute(
                "SELECT rec_id, quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                (user_id, str(prem_id)),
            ).fetchone()
            if prow and 0 < int(prow["quantity"]) < 1_000_000_000_000:
                vip_days = int(load_server_config().get("starter_economy", {}).get("vip_days", 7))
                new_exp = (int(time.time() * 1000) + vip_days * 86400 * 1000) if vip_days > 0 else 0
                conn.execute(
                    "UPDATE profile_records SET quantity = ?, updated_at = ? WHERE user_id = ? AND rec_id = ?",
                    (new_exp, int(time.time()), user_id, prow["rec_id"]),
                )
                conn.execute(
                    "UPDATE profiles SET saved = MAX(saved + 1, ?) WHERE user_id = ?",
                    (int(time.time() * 1000), user_id),
                )

        # Auto-heal legacy starter equipment root ownership (`parent_id = 0` cat 5 & cat 9 for owned units!)
        uid1_to_unit = {str(u["uid1"]): u for u in meta["units"].values()}
        root_rows = conn.execute(
            "SELECT item_id FROM profile_records WHERE user_id = ? AND parent_id = '0' AND quantity > 0",
            (user_id,),
        ).fetchall()
        root_item_ids = {str(r["item_id"]) for r in root_rows}
        missing_root_eqs: list[str] = []
        for iid in list(root_item_ids):
            uinfo = uid1_to_unit.get(iid)
            if not uinfo:
                continue
            for eq in uinfo.get("starter_equipments", []):
                for key_f in ("uid", "eq_uid"):
                    ev_id = str(eq.get(key_f) or "0")
                    if ev_id != "0" and ev_id not in root_item_ids:
                        root_item_ids.add(ev_id)
                        missing_root_eqs.append(ev_id)
        if missing_root_eqs:
            nxt = int(prof["next_rec_id"])
            now = int(time.time())
            to_ins = []
            for ev_id in missing_root_eqs:
                to_ins.append((user_id, str(nxt), ev_id, "0", 1, "", now, now))
                nxt += 1
            conn.executemany(
                "INSERT INTO profile_records (user_id, rec_id, item_id, parent_id, quantity, data_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                to_ins,
            )
            conn.execute("UPDATE profiles SET next_rec_id = ?, saved = saved + 1 WHERE user_id = ?", (nxt, user_id))
            prof = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (user_id,)).fetchone()

        # Auto-heal per-commander Talent Points (`arena_commander_talent_points` ROOT `parent_id = '0'`!)
        # and Tier 1/3/5 base abilities for all owned commanders (migrates legacy profiles cleanly!)
        tp_legacy_id = str(meta["currencies"].get("commander_talent_points") or "0")
        if tp_legacy_id != "0":
            stale_tp = conn.execute(
                "SELECT COUNT(*) AS c FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id != '0' AND quantity > 0",
                (user_id, tp_legacy_id),
            ).fetchone()
            if stale_tp and int(stale_tp["c"]) > 0:
                conn.execute(
                    "UPDATE profile_records SET quantity = 0 WHERE user_id = ? AND item_id = ? AND parent_id != '0'",
                    (user_id, tp_legacy_id),
                )
                conn.execute("UPDATE profiles SET saved = saved + 1 WHERE user_id = ?", (user_id,))

        uid_to_cmd = {str(ci["uid"]): (ck, ci) for ck, ci in meta["commanders"].items()}
        owned_cmds = conn.execute(
            "SELECT rec_id, item_id FROM profile_records WHERE user_id = ? AND parent_id = '0' AND quantity > 0",
            (user_id,),
        ).fetchall()
        heal_ins: list[tuple] = []
        nxt_id = int(prof["next_rec_id"])
        now_ts = int(time.time())
        for oc in owned_cmds:
            pair = uid_to_cmd.get(str(oc["item_id"]))
            if not pair:
                continue
            ckey, cinfo = pair
            cmd_rid = str(oc["rec_id"])
            ch_rows = conn.execute(
                "SELECT item_id FROM profile_records WHERE user_id = ? AND parent_id = ? AND quantity > 0",
                (user_id, cmd_rid),
            ).fetchall()
            ch_iids = {str(r["item_id"]) for r in ch_rows}
            tier_by_uid = {str(tv): int(tk) for tk, tv in cinfo.get("tier_uids", {}).items() if tv and str(tv) != "0"}
            cmd_tier = 1
            for iid in ch_iids:
                if iid in tier_by_uid:
                    cmd_tier = max(cmd_tier, tier_by_uid[iid])
            # Ensure all base abilities for tiers <= cmd_tier are unlocked
            for t_str, ab_uids in cinfo.get("base_abilities_by_tier", {}).items():
                if int(t_str) <= cmd_tier:
                    for ab_u in ab_uids:
                        if str(ab_u) not in ch_iids:
                            ch_iids.add(str(ab_u))
                            heal_ins.append((user_id, str(nxt_id), str(ab_u), cmd_rid, 1, "", now_ts, now_ts))
                            nxt_id += 1
            # Ensure root `tp_uid` exists for commanders at Tier >= 2 (if no record exists at all yet)
            tp_uid = str(cinfo.get("tp_uid") or "0")
            if tp_uid != "0" and cmd_tier >= 2:
                has_tp_row = conn.execute(
                    "SELECT 1 FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                    (user_id, tp_uid),
                ).fetchone()
                if not has_tp_row:
                    total_tp = sum(
                        int(cinfo.get("tp_by_tier", {}).get(str(t), 0))
                        for t in range(1, cmd_tier + 1)
                    )
                    # Subtract TP already spent on non-base abilities of this commander
                    spent_tp = 0
                    for ab_entry in meta.get("commander_abilities", {}).get(ckey, []):
                        if ab_entry.get("is_upgrade", 1) == 0:
                            continue
                        for lv in ab_entry.get("levels", []):
                            if str(lv["uid"]) in ch_iids:
                                spent_tp += max(1, int(lv.get("tp_cost", 1)))
                    avail_tp = max(0, total_tp - spent_tp)
                    heal_ins.append((user_id, str(nxt_id), tp_uid, "0", avail_tp, "", now_ts, now_ts))
                    nxt_id += 1
        if heal_ins:
            conn.executemany(
                "INSERT INTO profile_records (user_id, rec_id, item_id, parent_id, quantity, data_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                heal_ins,
            )
            conn.execute("UPDATE profiles SET next_rec_id = ?, saved = saved + 1 WHERE user_id = ?", (nxt_id, user_id))

    # ------------------------------------------------------------------
    # Profile Serialization (`/profile/`) & Properties (`/property`)
    # ------------------------------------------------------------------
    def get_full_profile(self, user_id: int) -> dict[str, Any]:
        with _DB_LOCK, self._connect() as conn:
            arow = conn.execute(
                "SELECT username, display_name FROM accounts WHERE user_id = ?", (user_id,)
            ).fetchone()
            dname = arow["display_name"] if arow else f"Commander{user_id}"
            self._heal_profile_if_needed(conn, user_id, dname)

            prof = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
            rows = conn.execute(
                "SELECT * FROM profile_records WHERE user_id = ? ORDER BY CAST(rec_id AS INTEGER) ASC",
                (user_id,),
            ).fetchall()

            # Only include active records (`quantity > 0`), parent records before child records,
            # in the exact 4-element compact array format `[parent_id, item_id, instance_id, quantity]`
            # parsed by `F2pProfile::parse` (`0x10bd7450`) & `F2pItem::parse_record_json` (`0x10c4e5a0`)!
            active_rows = [r for r in rows if int(r["quantity"]) > 0]
            sorted_rows = sorted(
                active_rows,
                key=lambda r: (0 if r["parent_id"] == "0" else 1, int(r["rec_id"])),
            )

            records_out = [self._serialize_record_array(r) for r in sorted_rows]
            props = json.loads(prof["properties_json"] or "{}")
            props_array = self._build_properties_array(conn, user_id, props)
            return {
                "user_id": str(user_id),
                "name": prof["name"],
                "saved": int(prof["saved"]),
                "profile_records": records_out,
                "properties": props_array,
                "active_boosters": [],
                "tokens": [],
                "missions": [],
                "achievements": [],
                "friends": self.get_friends_list(user_id, conn=conn),
            }

    @staticmethod
    def _serialize_record_array(r: sqlite3.Row | dict) -> list[int]:
        return [
            int(r["parent_id"]),
            int(r["item_id"]),
            int(r["rec_id"]),
            int(r["quantity"]),
        ]

    @staticmethod
    def _build_properties_array(
        conn: sqlite3.Connection, user_id: int, props: dict[str, Any]
    ) -> list[list[Any]]:
        """
        Builds the exact 4-element array schema expected by `F2pProfile::parse_properties` (`0x10bd8940`):
          - `["active_commander", 0, 0, <uint64 commander record id>]`
          - `["active_title", 0, 0, <uint64 portrait/title uid>]`
          - `["tutorial_progress_level", 0, 0, <int>]`
          - `["user_level", 0, 0, "<str>"]`
          - `["<key>", 0, 0, "<str>"]` for all other string properties
        """
        meta = get_catalog_meta()
        out: list[list[Any]] = []

        # Resolve active_commander record id (uint64)
        active_cmd_rec_id = props.get("active_commander")
        if active_cmd_rec_id is None or not str(active_cmd_rec_id).isdigit():
            sel_ckey = str(props.get("selected_commander") or "rom_germanicus")
            cinfo = meta["commanders"].get(sel_ckey) or meta["commanders"].get("rom_germanicus")
            if cinfo:
                crow = conn.execute(
                    "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                    (user_id, str(cinfo["uid"])),
                ).fetchone()
                if crow:
                    active_cmd_rec_id = int(crow["rec_id"])
        if active_cmd_rec_id is not None and str(active_cmd_rec_id).isdigit():
            out.append(["active_commander", 0, 0, int(active_cmd_rec_id)])

        # Resolve active_title (uint64 owned portrait `item_id` UID, e.g. 9000000000000001002!)
        valid_portrait_uids = {str(p["uid"]) for p in meta.get("portraits", [])}
        raw_at = str(props.get("active_title") or "")
        active_title_uid = None
        if raw_at in valid_portrait_uids:
            active_title_uid = int(raw_at)
        elif raw_at.isdigit():
            ar = conn.execute(
                "SELECT item_id FROM profile_records WHERE user_id = ? AND rec_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                (user_id, raw_at),
            ).fetchone()
            if ar and str(ar["item_id"]) in valid_portrait_uids:
                active_title_uid = int(ar["item_id"])
        if active_title_uid is None:
            active_title_uid = int(meta["default_portrait_uid"])
        out.append(["active_title", 0, 0, active_title_uid])

        # Tutorial progress (int) & user_level (string)
        tut_lvl = props.get("tutorial_progress_level", 100)
        try:
            tut_lvl_int = int(tut_lvl)
        except (TypeError, ValueError):
            tut_lvl_int = 100
        out.append(["tutorial_progress_level", 0, 0, tut_lvl_int])
        out.append(["user_level", 0, 0, str(props.get("user_level", "1"))])

        # VIP / Premium Account expiry timestamp in Unix milliseconds (`0x10bd8940` -> `0x10bdddc3` -> `[F2pProfile + 0x48]`)!
        # `0x10d199e0` (Top-bar VIP badge + countdown `7d 0h`) and `0x10d699e0` (`is_premium_active`)
        # BOTH read `"premium_one_minute"` from the uint64 property map `[F2pProfile + 0x48]`!
        prem_uid = meta["currencies"].get("premium_one_minute")
        if prem_uid:
            prow = conn.execute(
                "SELECT quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                (user_id, str(prem_uid)),
            ).fetchone()
            if prow and int(prow["quantity"]) > 0x7FFFFFFF:
                out.append(["premium_one_minute", 0, 0, int(prow["quantity"])])

        handled = {"active_commander", "active_title", "tutorial_progress_level", "user_level", "premium_one_minute"}
        for k, v in props.items():
            if k in handled or v is None:
                continue
            out.append([str(k), 0, 0, str(v)])
        return out

    @staticmethod
    def _serialize_record(r: sqlite3.Row | dict) -> dict[str, Any]:
        return {
            "id": int(r["rec_id"]),
            "item_id": int(r["item_id"]),
            "parent_id": int(r["parent_id"]),
            "quantity": int(r["quantity"]),
            "data": r["data_json"] or "",
            "created_at": int(r["created_at"]),
            "updated_at": int(r["updated_at"]),
        }

    def update_properties(self, user_id: int, updates: dict[str, Any]) -> dict[str, Any]:
        meta = get_catalog_meta()
        valid_portraits = {str(p["uid"]) for p in meta.get("portraits", [])}
        with _DB_LOCK, self._connect() as conn:
            prof = conn.execute("SELECT properties_json FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
            if not prof:
                return {}
            props = json.loads(prof["properties_json"] or "{}")
            for k, v in updates.items():
                if k in ("active_title", "active_portrait"):
                    sv = str(v).strip()
                    resolved_uid = None
                    # 1. Portrait `item_id` UID (exact value sent by `Arena.exe` `0x10bf5ba0`!)
                    if sv in valid_portraits:
                        resolved_uid = sv
                    # 2. Or owned portrait record `rec_id` -> resolve to its `item_id`
                    elif sv.isdigit():
                        ar = conn.execute(
                            "SELECT item_id FROM profile_records WHERE user_id = ? AND rec_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                            (user_id, sv),
                        ).fetchone()
                        if ar and str(ar["item_id"]) in valid_portraits:
                            resolved_uid = str(ar["item_id"])
                    # 3. Or portrait db_key -> resolve to its `item_id`
                    if not resolved_uid:
                        by_key = {p["key"]: str(p["uid"]) for p in meta.get("portraits", [])}
                        if sv in by_key:
                            resolved_uid = by_key[sv]
                    if resolved_uid:
                        props["active_title"] = resolved_uid
                elif k == "active_commander":
                    props[k] = str(v)
                    # Also sync `selected_commander` key when client switches commander via rec_id
                    if str(v).isdigit():
                        crow = conn.execute(
                            "SELECT item_id FROM profile_records WHERE user_id = ? AND rec_id = ? LIMIT 1",
                            (user_id, str(v)),
                        ).fetchone()
                        if crow:
                            uid_to_ckey = {str(ci["uid"]): ck for ck, ci in meta["commanders"].items()}
                            ck = uid_to_ckey.get(str(crow["item_id"]))
                            if ck:
                                props["selected_commander"] = ck
                                props["selected_faction"] = meta["commanders"][ck]["faction"]
                else:
                    props[k] = str(v) if not isinstance(v, (str, int, float, bool)) else v
            conn.execute(
                "UPDATE profiles SET properties_json = ?, saved = MAX(saved + 1, ?) WHERE user_id = ?",
                (json.dumps(props), int(time.time() * 1000), user_id),
            )
            return props

    def get_vip_info(self, user_id: int) -> dict[str, Any]:
        meta = get_catalog_meta()
        prem_id = meta["currencies"].get("premium_one_minute")
        now_ms = int(time.time() * 1000)
        if not prem_id:
            return {"active": False, "expiry_ms": 0, "remaining_hours": 0.0}
        with _DB_LOCK, self._connect() as conn:
            row = conn.execute(
                "SELECT quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                (user_id, str(prem_id)),
            ).fetchone()
            exp = int(row["quantity"]) if row else 0
            active = exp > now_ms
            rem_h = round((exp - now_ms) / 3600000.0, 1) if active else 0.0
            return {"active": active, "expiry_ms": exp, "remaining_hours": rem_h}

    def get_onboarding_seen(self, user_id: int) -> bool:
        with _DB_LOCK, self._connect() as conn:
            row = conn.execute("SELECT onboarding_seen FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
            return bool(row and int(row["onboarding_seen"]) != 0)

    def mark_onboarding_seen(self, user_id: int, tutorial_level: int = 4) -> dict[str, Any]:
        with _DB_LOCK, self._connect() as conn:
            prof = conn.execute("SELECT properties_json FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
            if prof:
                props = json.loads(prof["properties_json"] or "{}")
                props["tutorial_progress_level"] = max(int(props.get("tutorial_progress_level") or 0), int(tutorial_level))
                props["ftue_complete"] = "true"
                props["tutorial_completed"] = "true"
                conn.execute(
                    "UPDATE profiles SET onboarding_seen = 1, properties_json = ?, saved = MAX(saved + 1, ?) WHERE user_id = ?",
                    (json.dumps(props), int(time.time() * 1000), user_id),
                )
        return self.get_full_profile(user_id)

    def get_queue_modes(self, user_id: int) -> list[str]:
        with _DB_LOCK, self._connect() as conn:
            row = conn.execute("SELECT queue_modes_json FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                return ["territory", "annihilation"]
            try:
                modes = json.loads(row["queue_modes_json"])
                valid = [m for m in modes if m in ("territory", "annihilation")]
                return valid or ["territory", "annihilation"]
            except Exception:
                return ["territory", "annihilation"]

    def set_queue_modes(self, user_id: int, modes: list[str]) -> list[str]:
        valid = [m for m in modes if m in ("territory", "annihilation")]
        if not valid:
            valid = ["territory", "annihilation"]
        with _DB_LOCK, self._connect() as conn:
            conn.execute(
                "UPDATE profiles SET queue_modes_json = ? WHERE user_id = ?",
                (json.dumps(valid), user_id),
            )
        return valid

    def get_preferred_map(self, user_id: int) -> str:
        prefs = self.get_match_prefs(user_id)
        return prefs["map"]

    def set_preferred_map(self, user_id: int, preferred_map: str) -> str:
        prefs = self.set_match_prefs(user_id, preferred_map=preferred_map)
        return prefs["map"]

    def get_match_prefs(self, user_id: int) -> dict[str, Any]:
        from server.maps_catalog import (
            ALL_BASE_KEYS,
            ALL_MAPS_MASK,
            mask_to_hex,
            normalize_preferred_maps,
        )

        modes = self.get_queue_modes(user_id)
        with _DB_LOCK, self._connect() as conn:
            row = conn.execute(
                "SELECT preferred_map, preferred_maps_json FROM profiles WHERE user_id = ?",
                (user_id,),
            ).fetchone()

        maps_list = list(ALL_BASE_KEYS)
        mask_int = ALL_MAPS_MASK
        if row:
            raw_json = row["preferred_maps_json"] or "[]"
            parsed: list[str] = []
            try:
                cand = json.loads(raw_json)
                if isinstance(cand, list):
                    parsed = [str(x) for x in cand if x]
            except Exception:
                parsed = []
            if parsed:
                maps_list, mask_int = normalize_preferred_maps(raw_maps=parsed)
            else:
                legacy_single = str(row["preferred_map"] or "random")
                if legacy_single and legacy_single != "random":
                    maps_list, mask_int = normalize_preferred_maps(raw_single=legacy_single)

        all_selected = mask_int == ALL_MAPS_MASK
        legacy_map = maps_list[0] if len(maps_list) == 1 else "random"
        return {
            "modes": modes,
            "maps": maps_list,
            "all_maps": all_selected,
            "mask": mask_to_hex(mask_int),
            "map": legacy_map,
        }

    def set_match_prefs(
        self,
        user_id: int,
        modes: list[str] | None = None,
        preferred_map: str | None = None,
        preferred_maps: list[str] | str | None = None,
        preferred_mask: str | int | None = None,
    ) -> dict[str, Any]:
        from server.maps_catalog import ALL_MAPS_MASK, normalize_preferred_maps

        if modes is not None:
            self.set_queue_modes(user_id, modes)

        if preferred_mask is not None or preferred_maps is not None or preferred_map is not None:
            maps_list, mask_int = normalize_preferred_maps(
                raw_maps=preferred_maps,
                raw_mask=preferred_mask,
                raw_single=preferred_map,
            )
            store_json = "[]" if mask_int == ALL_MAPS_MASK else json.dumps(maps_list, separators=(",", ":"))
            legacy_single = maps_list[0] if len(maps_list) == 1 else "random"
            with _DB_LOCK, self._connect() as conn:
                conn.execute(
                    "UPDATE profiles SET preferred_map = ?, preferred_maps_json = ? WHERE user_id = ?",
                    (legacy_single, store_json, user_id),
                )

        return self.get_match_prefs(user_id)

    # ------------------------------------------------------------------
    # Transactional `/event/` Purchase Option & Loadout Processor
    # ------------------------------------------------------------------
    def apply_events(self, user_id: int, events: list[dict[str, Any]]) -> dict[str, Any]:
        """
        Processes client `/event/` array (`[{"purchase_option": "...", "parent_id": u64, "receiving_parent_id": u64, "quantity": int, "data": ...}]`)
        and returns `{"profile_records": [...delta records...], "tokens": [], "active_boosters": []}`
        matching `0x10be06b0`!
        """
        meta = get_catalog_meta()
        currencies = meta["currencies"]
        po_actions = meta["po_actions"]
        now = int(time.time())

        deltas: dict[str, dict[str, Any]] = {}
        # Exact ordered delta ledger for `game.dll`'s `"result": "ok"` incremental applier (`0x10bff3f0..0x10bff772`):
        #   - `rec_before[rid] = (item_id, parent_id, initial_qty_before_batch)`
        #   - `rec_after[rid]  = (item_id, parent_id, final_qty_after_batch)`
        rec_before: dict[str, tuple[str, str, int]] = {}
        rec_after: dict[str, tuple[str, str, int]] = {}
        vip_granted_mins = 0

        with _DB_LOCK, self._connect() as conn:
            prof = conn.execute("SELECT next_rec_id FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
            if not prof:
                return {"profile_records": [], "events": [], "tokens": [], "active_boosters": []}
            next_id = int(prof["next_rec_id"])

            def alloc_rec_id() -> str:
                nonlocal next_id
                r = str(next_id)
                next_id += 1
                return r

            def track_mutation(rid: str, iid: str, pid: str, old_qty: int, new_qty: int):
                if rid not in rec_before:
                    rec_before[rid] = (iid, pid, int(old_qty))
                rec_after[rid] = (iid, pid, int(new_qty))

            def zero_record_and_children(rid: str):
                target = conn.execute(
                    "SELECT * FROM profile_records WHERE user_id = ? AND rec_id = ? AND quantity > 0",
                    (user_id, str(rid)),
                ).fetchone()
                if not target:
                    return
                children = conn.execute(
                    "SELECT * FROM profile_records WHERE user_id = ? AND parent_id = ? AND quantity > 0",
                    (user_id, str(rid)),
                ).fetchall()
                for ch in children:
                    zero_record_and_children(str(ch["rec_id"]))
                old_q = int(target["quantity"])
                conn.execute(
                    "UPDATE profile_records SET quantity = 0, updated_at = ? WHERE user_id = ? AND rec_id = ?",
                    (now, user_id, str(rid)),
                )
                track_mutation(str(rid), str(target["item_id"]), str(target["parent_id"]), old_q, 0)
                deltas[str(rid)] = self._serialize_record({**dict(target), "quantity": 0, "updated_at": now})

            def upsert_record(
                item_id: str | int,
                parent_id: str | int = "0",
                qty_delta: int | None = None,
                qty_exact: int | None = None,
                data_str: str = "",
                allow_multiple_siblings: bool = False,
            ) -> dict[str, Any]:
                iid = str(item_id)
                pid = str(parent_id)
                existing = None
                if not allow_multiple_siblings:
                    existing = conn.execute(
                        "SELECT * FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = ? LIMIT 1",
                        (user_id, iid, pid),
                    ).fetchone()
                if existing:
                    rid = str(existing["rec_id"])
                    old_qty = int(existing["quantity"])
                    new_qty = old_qty + int(qty_delta or 0) if qty_exact is None else int(qty_exact)
                    new_qty = max(0, new_qty)
                    d_out = data_str if data_str else (existing["data_json"] or "")
                    conn.execute(
                        "UPDATE profile_records SET quantity = ?, data_json = ?, updated_at = ? WHERE user_id = ? AND rec_id = ?",
                        (new_qty, d_out, now, user_id, rid),
                    )
                    track_mutation(rid, iid, pid, old_qty, new_qty)
                    rec_dict = {
                        "rec_id": rid,
                        "item_id": iid,
                        "parent_id": pid,
                        "quantity": new_qty,
                        "data_json": d_out,
                        "created_at": existing["created_at"],
                        "updated_at": now,
                    }
                    deltas[rid] = self._serialize_record(rec_dict)
                    return rec_dict
                else:
                    rid = alloc_rec_id()
                    init_qty = int(qty_exact if qty_exact is not None else (qty_delta if qty_delta is not None else 1))
                    init_qty = max(0, init_qty)
                    conn.execute(
                        """
                        INSERT INTO profile_records (user_id, rec_id, item_id, parent_id, quantity, data_json, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (user_id, rid, iid, pid, init_qty, data_str, now, now),
                    )
                    if init_qty > 0:
                        track_mutation(rid, iid, pid, 0, init_qty)
                    rec_dict = {
                        "rec_id": rid,
                        "item_id": iid,
                        "parent_id": pid,
                        "quantity": init_qty,
                        "data_json": data_str,
                        "created_at": now,
                        "updated_at": now,
                    }
                    deltas[rid] = self._serialize_record(rec_dict)
                    return rec_dict

            def adjust_currency(curr_name: str, delta: int, parent_rec_id: str = "0", curr_inst_id: str = "0") -> dict[str, Any] | None:
                if curr_name not in currencies:
                    return None
                cid = currencies[curr_name]
                row = None
                if curr_inst_id and curr_inst_id != "0":
                    row = conn.execute(
                        "SELECT * FROM profile_records WHERE user_id = ? AND rec_id = ? LIMIT 1",
                        (user_id, curr_inst_id),
                    ).fetchone()
                    if row:
                        parent_rec_id = str(row["parent_id"])
                        cid = str(row["item_id"])
                if not row:
                    row = conn.execute(
                        "SELECT * FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = ? LIMIT 1",
                        (user_id, cid, parent_rec_id),
                    ).fetchone()
                if delta == 0:
                    return dict(row) if row else None
                if not row and parent_rec_id == "0" and delta < 0 and curr_name in ("unit_xp_cents", "commander_xp_cents"):
                    # Client sometimes sends `parent_id=0` with a temp/stale `currency_instance_id` on
                    # `purchase_<faction>_<unit>_unit_xp_cents` or `tier_<n>_<cmd>_cxp` right after conversion.
                    # Spend from the matching unit/commander XP row with enough balance (never create a root XP row!).
                    row = conn.execute(
                        "SELECT * FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id != '0' AND quantity >= ? ORDER BY updated_at DESC, quantity DESC LIMIT 1",
                        (user_id, cid, -delta),
                    ).fetchone()
                    if row:
                        parent_rec_id = str(row["parent_id"])
                    else:
                        # Otherwise spend from global `free_xp_cents` directly
                        row = conn.execute(
                            "SELECT * FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                            (user_id, currencies["free_xp_cents"]),
                        ).fetchone()
                        if row:
                            return upsert_record(currencies["free_xp_cents"], "0", qty_delta=delta)
                if not row and parent_rec_id != "0" and delta < 0:
                    # Fallback to global free_xp_cents ONLY when spending (`delta < 0`) and local XP record is absent!
                    # (NEVER redirect `delta > 0` credits like `convert_free_xp_cents_to_unit_xp_cents` back to free_xp!)
                    row = conn.execute(
                        "SELECT * FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                        (user_id, currencies["free_xp_cents"]),
                    ).fetchone()
                    if row:
                        return upsert_record(currencies["free_xp_cents"], "0", qty_delta=delta)
                if row and delta < 0 and int(row["quantity"]) + delta < 0 and parent_rec_id != "0":
                    # Deduct available local XP + remainder from global free_xp_cents
                    rem = int(row["quantity"]) + delta
                    upsert_record(cid, parent_rec_id, qty_exact=0)
                    return upsert_record(currencies["free_xp_cents"], "0", qty_delta=rem)
                return upsert_record(cid, parent_rec_id, qty_delta=delta)

            def emit_ev(*_args, **_kwargs):
                # Handled automatically with topological safety by the `(rec_before, rec_after)` delta ledger below!
                return

            def find_cmd_rec_id(ckey: str) -> str | None:
                cinfo = meta["commanders"].get(ckey)
                if not cinfo:
                    return None
                r = conn.execute(
                    "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                    (user_id, str(cinfo["uid"])),
                ).fetchone()
                return str(r["rec_id"]) if r else None

            def find_owned_unit_rec_id(ukey: str) -> str | None:
                uinfo = meta["units"].get(ukey)
                if not uinfo:
                    return None
                r = conn.execute(
                    "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                    (user_id, str(uinfo["uid1"])),
                ).fetchone()
                return str(r["rec_id"]) if r else None

            # Track newly equipped squad unit rec_ids within the same multi-event batch
            # (so `replenish_cost_*` / `equip_<unit>_<eq>` immediately following `equip_<cmd>_<unit>`
            # in a Replace/Add-to-Squad batch bind to the newly created squad unit!).
            batch_equipped_sq_by_unit: dict[str, str] = {}

            for ev in events:
                po_id = str(ev.get("po") or ev.get("purchase_option") or ev.get("id") or "")
                qty_mult = max(1, int(ev.get("po_quantity") or ev.get("quantity") or 1))
                ev_parent = str(ev.get("parent_id") or "0")
                ev_recv_parent = str(ev.get("receiving_parent_id") or ev_parent or "0")
                ev_curr_inst = str(ev.get("currency_instance_id") or "0")
                ev_recv_inst = str(ev.get("receiving_instance_id") or "0")

                # Special built-in event: `restock_consumable` (`0x10be09b3`)
                if po_id == "restock_consumable" or ev.get("restock_consumable"):
                    target_rec = ev_recv_parent if ev_recv_parent != "0" else ev_parent
                    if target_rec != "0":
                        r = conn.execute(
                            "SELECT * FROM profile_records WHERE user_id = ? AND rec_id = ?",
                            (user_id, target_rec),
                        ).fetchone()
                        if r:
                            upsert_record(r["item_id"], r["parent_id"], qty_exact=max(1, qty_mult))
                    continue

                # Built-in utility POs from `catalogue.json`
                if po_id == "reroll_daily_mission":
                    adjust_currency("gold_cents", -1000 * qty_mult, "0", ev_curr_inst)
                    continue
                if po_id == "start_custom_game":
                    adjust_currency("silver_cents", -500000 * qty_mult, "0", ev_curr_inst)
                    continue
                if po_id == "reward_b1_tutorial_complete":
                    adjust_currency("free_xp_cents", 100000 * qty_mult, "0")
                    continue
                if po_id == "claim_b1_tutorial_complete":
                    upsert_record("10939299129483219940", "0", qty_exact=1)
                    continue

                act = get_runtime_po_action(po_id) or po_actions.get(po_id)
                if not act:
                    # Dynamic fallback parser for `equip_ability_<cmd_or_uid>_<ab_uid>` / `unequip_ability_...`
                    if po_id.startswith("equip_ability_"):
                        if ev_recv_parent != "0" and ev.get("receiving_item_id"):
                            upsert_record(ev["receiving_item_id"], ev_recv_parent, qty_exact=1)
                    continue

                op = act["op"]

                if op == "buy_commander":
                    ckey = act["commander_key"]
                    cinfo = meta["commanders"][ckey]
                    existing_cmd = find_cmd_rec_id(ckey)
                    if not existing_cmd:
                        curr_rec = adjust_currency(act["currency"], -int(act["cost"]), "0", ev_curr_inst)
                        # Provision full commander + Tier 1 + default skin + Tier 1 abilities + 3 starting squad units!
                        cmd_rec = upsert_record(cinfo["uid"], "0", qty_exact=1)
                        cid_str = str(cmd_rec["rec_id"])
                        if cinfo.get("tier1_uid") and cinfo["tier1_uid"] != "0":
                            upsert_record(cinfo["tier1_uid"], cid_str, qty_exact=1)
                        if cinfo.get("default_skin_uid") and cinfo["default_skin_uid"] != "0":
                            upsert_record(cinfo["default_skin_uid"], "0", qty_exact=1)
                            upsert_record(cinfo["default_skin_uid"], cid_str, qty_exact=1)
                        for ab_uid in cinfo.get("tier1_ability_level_uids", []):
                            upsert_record(ab_uid, cid_str, qty_exact=1)
                        upsert_record(currencies["commander_xp_cents"], cid_str, qty_exact=0)
                        tp_t1 = int(cinfo.get("tp_by_tier", {}).get("1", 0))
                        if cinfo.get("tp_uid") and str(cinfo["tp_uid"]) != "0" and tp_t1 > 0:
                            upsert_record(cinfo["tp_uid"], "0", qty_delta=tp_t1)
                        for slot_i, ukey in enumerate(cinfo.get("starting_units", [])[:3]):
                            uinfo = meta["units"].get(ukey)
                            if not uinfo:
                                continue
                            if not find_owned_unit_rec_id(ukey):
                                u_root = upsert_record(uinfo["uid1"], "0", qty_exact=1)
                                upsert_record(currencies["unit_xp_cents"], u_root["rec_id"], qty_exact=50000)
                                for eq in uinfo.get("starter_equipments", []):
                                    if eq.get("uid") and eq["uid"] != "0":
                                        upsert_record(eq["uid"], "0", qty_exact=1)
                                        upsert_record(eq["uid"], u_root["rec_id"], qty_exact=1)
                                    if eq.get("eq_uid") and eq["eq_uid"] != "0":
                                        upsert_record(eq["eq_uid"], "0", qty_exact=1)
                            sq_rec = upsert_record(
                                uinfo["uid1"],
                                cid_str,
                                qty_exact=1,
                                data_str=json.dumps({"slot": slot_i}),
                                allow_multiple_siblings=True,
                            )
                            max_str = int(uinfo.get("max_strength", 100))
                            if uinfo.get("uid2") and uinfo["uid2"] != "0":
                                upsert_record(uinfo["uid2"], sq_rec["rec_id"], qty_exact=max_str)
                            for eq in uinfo.get("starter_equipments", []):
                                if eq.get("uid") and eq["uid"] != "0":
                                    upsert_record(eq["uid"], sq_rec["rec_id"], qty_exact=1)
                            for au in uinfo.get("unit_ability_uids", []):
                                upsert_record(au, sq_rec["rec_id"], qty_exact=1)
                        emit_ev("0", cmd_rec, curr_rec)

                elif op in ("unlock_unit", "buy_unit"):
                    ukey = act["unit_key"]
                    uinfo = meta["units"][ukey]
                    curr = act["currency"]
                    cost = int(act["cost"])
                    p_curr = ev_parent if (curr == "unit_xp_cents" and ev_parent != "0") else "0"
                    curr_rec = None
                    recv_rec = None
                    recv_parent = "0"
                    u_root_id = find_owned_unit_rec_id(ukey)
                    if not u_root_id:
                        curr_rec = adjust_currency(curr, -cost, p_curr, ev_curr_inst)
                        u_root = upsert_record(uinfo["uid1"], "0", qty_exact=1)
                        recv_rec = u_root
                        u_root_id = str(u_root["rec_id"])
                        for eq in uinfo.get("starter_equipments", []):
                            if eq.get("uid") and eq["uid"] != "0":
                                upsert_record(eq["uid"], "0", qty_exact=1)
                                upsert_record(eq["uid"], u_root_id, qty_exact=1)
                            if eq.get("eq_uid") and eq["eq_uid"] != "0":
                                upsert_record(eq["eq_uid"], "0", qty_exact=1)
                    # If client bought directly into a commander slot (`purchase_<cmd>_<unit>_silver_cents` with parent_id = cmd_rec_id), equip it too!
                    if op == "buy_unit" and (ev_recv_parent != "0" or act.get("commander_key")):
                        cmd_rid = ev_recv_parent if ev_recv_parent != "0" else find_cmd_rec_id(act.get("commander_key", ""))
                        if cmd_rid and cmd_rid != "0":
                            cmd_uids = {str(ci["uid"]) for ci in meta["commanders"].values()}
                            crow = conn.execute(
                                "SELECT item_id FROM profile_records WHERE user_id = ? AND rec_id = ? AND quantity > 0",
                                (user_id, cmd_rid),
                            ).fetchone()
                            if crow and str(crow["item_id"]) in cmd_uids:
                                if not curr_rec:
                                    curr_rec = adjust_currency(curr, -cost, "0", ev_curr_inst)
                                active_sq = conn.execute(
                                    "SELECT * FROM profile_records WHERE user_id = ? AND parent_id = ? AND quantity > 0",
                                    (user_id, cmd_rid),
                                ).fetchall()
                                unit_uid_set = {str(u["uid1"]) for u in meta["units"].values()}
                                active_unit_rows = [r for r in active_sq if str(r["item_id"]) in unit_uid_set]
                                if len(active_unit_rows) < 3:
                                    used_slots = set()
                                    for r in active_unit_rows:
                                        try:
                                            used_slots.add(int(json.loads(r["data_json"] or "{}").get("slot", -1)))
                                        except Exception:
                                            pass
                                    slot_i = next((s for s in (0, 1, 2) if s not in used_slots), 0)
                                    sq_rec = upsert_record(
                                        uinfo["uid1"],
                                        cmd_rid,
                                        qty_exact=1,
                                        data_str=json.dumps({"slot": slot_i}),
                                        allow_multiple_siblings=True,
                                    )
                                    recv_rec = sq_rec
                                    recv_parent = cmd_rid
                                    max_str = int(uinfo.get("max_strength", 100))
                                    if uinfo.get("uid2") and uinfo["uid2"] != "0":
                                        upsert_record(uinfo["uid2"], sq_rec["rec_id"], qty_exact=max_str)
                                    for eq in uinfo.get("starter_equipments", []):
                                        if eq.get("uid") and eq["uid"] != "0":
                                            upsert_record(eq["uid"], sq_rec["rec_id"], qty_exact=1)
                                    for au in uinfo.get("unit_ability_uids", []):
                                        upsert_record(au, sq_rec["rec_id"], qty_exact=1)
                                    for du in uinfo.get("deployable_uids", []):
                                        upsert_record(du, sq_rec["rec_id"], qty_exact=1)
                    if recv_rec:
                        emit_ev(recv_parent, recv_rec, curr_rec)

                elif op == "replenish_unit":
                    ukey = act["unit_key"]
                    uinfo = meta["units"].get(ukey, {})
                    uid2 = str(act.get("uid2") or uinfo.get("uid2") or "0")
                    max_str = int(uinfo.get("max_strength", 100))
                    cost = int(act.get("cost", 10)) * qty_mult
                    adjust_currency("silver_cents", -cost, "0")
                    target_sq = ev_recv_parent if ev_recv_parent != "0" else ev_parent
                    if ukey in batch_equipped_sq_by_unit:
                        # Squad unit was just created in this same batch with full `max_str`
                        target_sq = batch_equipped_sq_by_unit[ukey]
                        if uid2 != "0":
                            upsert_record(uid2, target_sq, qty_exact=max_str)
                    elif ev_recv_inst != "0":
                        r = conn.execute(
                            "SELECT * FROM profile_records WHERE user_id = ? AND rec_id = ?",
                            (user_id, ev_recv_inst),
                        ).fetchone()
                        if r:
                            new_q = min(max_str, int(r["quantity"]) + qty_mult)
                            upsert_record(r["item_id"], r["parent_id"], qty_exact=new_q)
                    elif target_sq != "0" and uid2 != "0":
                        r = conn.execute(
                            "SELECT * FROM profile_records WHERE user_id = ? AND parent_id = ? AND item_id = ?",
                            (user_id, target_sq, uid2),
                        ).fetchone()
                        cur_q = int(r["quantity"]) if r else 0
                        upsert_record(uid2, target_sq, qty_exact=min(max_str, cur_q + qty_mult))

                elif op == "refund_unit":
                    # `refund_cost_<faction>_<unit>` is sent during squad unit removal/replacement with:
                    #   `parent_id = squad_unit_rec_id`, `receiving_instance_id = uid2_headcount_rec_id`,
                    #   `po_quantity = current_soldier_count`.
                    # It ONLY refunds the `uid2` headcount record into silver — the subsequent
                    # `unequip_<cmd>_<unit>` event in the batch removes the squad unit (`uid1`) itself!
                    ukey = act["unit_key"]
                    uinfo = meta["units"].get(ukey, {})
                    uid1 = str(act["uid1"])
                    uid2 = str(uinfo.get("uid2") or "0")
                    refund_amt = int(act.get("refund", 0))

                    # 1. Prefer refunding the `uid2` soldier headcount record if targeted directly
                    headcount_row = None
                    if ev_recv_inst and ev_recv_inst != "0":
                        r = conn.execute(
                            "SELECT * FROM profile_records WHERE user_id = ? AND rec_id = ? AND quantity > 0",
                            (user_id, ev_recv_inst),
                        ).fetchone()
                        if r and str(r["item_id"]) == uid2:
                            headcount_row = r
                    if not headcount_row and ev_parent != "0" and uid2 != "0":
                        headcount_row = conn.execute(
                            "SELECT * FROM profile_records WHERE user_id = ? AND parent_id = ? AND item_id = ? AND quantity > 0 LIMIT 1",
                            (user_id, ev_parent, uid2),
                        ).fetchone()

                    if headcount_row:
                        cur_q = int(headcount_row["quantity"])
                        new_q = max(0, cur_q - qty_mult)
                        upsert_record(headcount_row["item_id"], headcount_row["parent_id"], qty_exact=new_q)
                        if refund_amt > 0:
                            adjust_currency("silver_cents", refund_amt * min(cur_q, qty_mult), "0")
                    else:
                        # Fallback if client sent a standalone refund targeting `uid1` directly
                        direct_sq = None
                        for cand_rid in (ev_recv_inst, ev_curr_inst, ev_parent):
                            if cand_rid and cand_rid != "0":
                                direct_sq = conn.execute(
                                    "SELECT * FROM profile_records WHERE user_id = ? AND rec_id = ? AND item_id = ? AND quantity > 0",
                                    (user_id, cand_rid, uid1),
                                ).fetchone()
                                if direct_sq:
                                    break
                        if direct_sq:
                            zero_record_and_children(str(direct_sq["rec_id"]))
                            if refund_amt > 0:
                                adjust_currency("silver_cents", refund_amt, "0")

                elif op == "equip_unit":
                    ckey = act.get("commander_key", "")
                    ukey = act["unit_key"]
                    uinfo = meta["units"][ukey]
                    cmd_rid = (
                        ev_recv_parent
                        if ev_recv_parent != "0"
                        else (ev_parent if ev_parent != "0" else find_cmd_rec_id(ckey))
                    )
                    if not cmd_rid:
                        continue
                    # Ensure unit is owned at root first
                    u_root_id = find_owned_unit_rec_id(ukey)
                    if not u_root_id:
                        u_root = upsert_record(uinfo["uid1"], "0", qty_exact=1)
                        u_root_id = str(u_root["rec_id"])
                        for eq in uinfo.get("starter_equipments", []):
                            if eq.get("uid") and eq["uid"] != "0":
                                upsert_record(eq["uid"], "0", qty_exact=1)
                                upsert_record(eq["uid"], u_root_id, qty_exact=1)
                            if eq.get("eq_uid") and eq["eq_uid"] != "0":
                                upsert_record(eq["eq_uid"], "0", qty_exact=1)

                    # Check active squad units under cmd_rid (max 3 slots!)
                    active_sq = conn.execute(
                        """
                        SELECT * FROM profile_records
                        WHERE user_id = ? AND parent_id = ? AND quantity > 0
                        """,
                        (user_id, cmd_rid),
                    ).fetchall()
                    unit_uid_set = {str(u["uid1"]) for u in meta["units"].values()}
                    active_unit_rows = [r for r in active_sq if str(r["item_id"]) in unit_uid_set]
                    if len(active_unit_rows) >= 3:
                        # Replace oldest or requested slot if client swaps directly
                        victim = active_unit_rows[0]
                        zero_record_and_children(str(victim["rec_id"]))
                        active_unit_rows = active_unit_rows[1:]

                    # Create new equipped squad unit record (`allow_multiple_siblings=True` so 3 identical units work!)
                    used_slots = set()
                    for r in active_unit_rows:
                        try:
                            used_slots.add(int(json.loads(r["data_json"] or "{}").get("slot", -1)))
                        except Exception:
                            pass
                    slot_i = next((s for s in (0, 1, 2) if s not in used_slots), 0)
                    sq_rec = upsert_record(
                        uinfo["uid1"],
                        cmd_rid,
                        qty_exact=1,
                        data_str=json.dumps({"slot": slot_i}),
                        allow_multiple_siblings=True,
                    )
                    batch_equipped_sq_by_unit[ukey] = str(sq_rec["rec_id"])
                    max_str = int(uinfo.get("max_strength", 100))
                    if uinfo.get("uid2") and uinfo["uid2"] != "0":
                        upsert_record(uinfo["uid2"], sq_rec["rec_id"], qty_exact=max_str)
                    # Charge authentic full-strength replenishment cost when `equip_unit` provisions a full squad unit
                    # (unless the same batch also contains an explicit `replenish_cost_*` event for this unit).
                    has_explicit_repl = any(
                        str(e.get("po") or e.get("purchase_option") or "").startswith("replenish_cost_")
                        and ukey in str(e.get("po") or e.get("purchase_option") or "")
                        for e in events
                    )
                    if not has_explicit_repl:
                        rep_unit_cost = int(uinfo.get("replenish_cost", 0)) * max_str
                        if rep_unit_cost > 0:
                            adjust_currency("silver_cents", -rep_unit_cost, "0")
                    # Copy ONLY owned unit's equipped `cat 5` equipment tree nodes (`eq["uid"]`), NOT `cat 9`!
                    owned_eqs = conn.execute(
                        "SELECT item_id FROM profile_records WHERE user_id = ? AND parent_id = ? AND quantity > 0",
                        (user_id, u_root_id),
                    ).fetchall()
                    valid_cat5_uids = {
                        str(e["uid"])
                        for e in (uinfo.get("all_equipments") or uinfo.get("starter_equipments") or [])
                        if e.get("uid") and str(e["uid"]) != "0"
                    }
                    copied_any = False
                    for oeq in owned_eqs:
                        oiid = str(oeq["item_id"])
                        if oiid in valid_cat5_uids:
                            upsert_record(oiid, sq_rec["rec_id"], qty_exact=1)
                            copied_any = True
                    if not copied_any:
                        for eq in uinfo.get("starter_equipments", []):
                            if eq.get("uid") and str(eq["uid"]) != "0":
                                upsert_record(eq["uid"], sq_rec["rec_id"], qty_exact=1)
                    for au in uinfo.get("unit_ability_uids", []):
                        upsert_record(au, sq_rec["rec_id"], qty_exact=1)
                    for du in uinfo.get("deployable_uids", []):
                        upsert_record(du, sq_rec["rec_id"], qty_exact=1)
                    emit_ev(cmd_rid, sq_rec)

                elif op == "unequip_unit":
                    ckey = act.get("commander_key", "")
                    uid1 = str(act["uid1"])
                    cmd_rid = ev_parent if ev_parent != "0" else (find_cmd_rec_id(ckey) if ckey else None)
                    # Client passes the exact squad unit's `rec_id` as `receiving_instance_id`, `currency_instance_id`, or `parent_id`!
                    direct_sq = None
                    for cand_rid in (ev_recv_inst, ev_curr_inst, ev_parent):
                        if cand_rid and cand_rid != "0":
                            direct_sq = conn.execute(
                                "SELECT * FROM profile_records WHERE user_id = ? AND rec_id = ? AND item_id = ? AND quantity > 0",
                                (user_id, cand_rid, uid1),
                            ).fetchone()
                            if direct_sq:
                                break
                    if not direct_sq and cmd_rid:
                        direct_sq = conn.execute(
                            "SELECT * FROM profile_records WHERE user_id = ? AND parent_id = ? AND item_id = ? AND quantity > 0 ORDER BY CAST(rec_id AS INTEGER) DESC LIMIT 1",
                            (user_id, cmd_rid, uid1),
                        ).fetchone()
                    if direct_sq:
                        zero_record_and_children(str(direct_sq["rec_id"]))

                elif op == "unlock_equipment":
                    # Stage 1 (`0x10bfdf00`: `unlock_<eq_key>_unit_xp_cents` / `free_xp_cents`):
                    # Deducts Unit XP (from `ev_parent` unit record, or Free XP fallback) and grants
                    # root `cat 9` (`item_eq_uid`, `parent_id = 0`) so `[profile + 0x110]` unlocks this equipment!
                    ukey = act["unit_key"]
                    eq_uid = str(act.get("eq_uid") or "0")
                    item_eq_uid = str(act.get("item_eq_uid") or "0")
                    curr = act["currency"]
                    cost = int(act["cost"])
                    p_curr = ev_parent if (curr == "unit_xp_cents" and ev_parent != "0") else (
                        (find_owned_unit_rec_id(ukey) or "0") if curr == "unit_xp_cents" else "0"
                    )
                    curr_rec = adjust_currency(curr, -cost, p_curr, ev_curr_inst)
                    recv_rec = None
                    if item_eq_uid != "0":
                        recv_rec = upsert_record(item_eq_uid, "0", qty_exact=1)
                    elif eq_uid != "0":
                        recv_rec = upsert_record(eq_uid, "0", qty_exact=1)
                    if recv_rec:
                        emit_ev("0", recv_rec, curr_rec)

                elif op in ("buy_equipment", "equip_equipment"):
                    # Stage 2 (`0x10be9240`: `purchase_<utkey>_<ek>` -> cat 5 `eq_uid`) & Equip (`equip_<utkey>_<ek>`):
                    # Grants root `cat 5` (`parent_id = 0` -> `[profile + 0xf8]`) and equips onto unit & squad instances,
                    # replacing any previously equipped item in the same equipment slot!
                    ukey = act["unit_key"]
                    eq_uid = str(act.get("eq_uid") or "0")
                    item_eq_uid = str(act.get("item_eq_uid") or "0")
                    slot_name = act.get("slot") or ""
                    curr_rec = None
                    if op == "buy_equipment":
                        curr = act["currency"]
                        cost = int(act["cost"])
                        curr_rec = adjust_currency(curr, -cost, "0", ev_curr_inst)

                    uinfo = meta["units"].get(ukey, {})
                    same_slot_cat5 = {
                        str(e["uid"])
                        for e in uinfo.get("all_equipments", [])
                        if slot_name and e.get("slot") == slot_name and str(e.get("uid")) != eq_uid
                    }

                    root_cat5 = None
                    if item_eq_uid != "0":
                        upsert_record(item_eq_uid, "0", qty_exact=1)
                    if eq_uid != "0":
                        root_cat5 = upsert_record(eq_uid, "0", qty_exact=1)

                    u_root_id = find_owned_unit_rec_id(ukey)
                    recv_rec = root_cat5
                    if u_root_id and eq_uid != "0":
                        for old_uid in same_slot_cat5:
                            old_r = conn.execute(
                                "SELECT rec_id FROM profile_records WHERE user_id = ? AND parent_id = ? AND item_id = ? AND quantity > 0",
                                (user_id, u_root_id, old_uid),
                            ).fetchone()
                            if old_r:
                                upsert_record(old_uid, u_root_id, qty_exact=0)
                        u_eq = upsert_record(eq_uid, u_root_id, qty_exact=1)
                        if op == "equip_equipment" and (ev_recv_parent == u_root_id or ev_recv_parent == "0"):
                            recv_rec = u_eq

                    # Also sync equipped slot on active squad instances of this unit!
                    sq_rows = conn.execute(
                        "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id != '0' AND quantity > 0",
                        (user_id, str(uinfo.get("uid1", "0"))),
                    ).fetchall()
                    for sqr in sq_rows:
                        sq_id = str(sqr["rec_id"])
                        if eq_uid != "0":
                            for old_uid in same_slot_cat5:
                                old_r = conn.execute(
                                    "SELECT rec_id FROM profile_records WHERE user_id = ? AND parent_id = ? AND item_id = ? AND quantity > 0",
                                    (user_id, sq_id, old_uid),
                                ).fetchone()
                                if old_r:
                                    upsert_record(old_uid, sq_id, qty_exact=0)
                            sq_eq = upsert_record(eq_uid, sq_id, qty_exact=1)
                            if op == "equip_equipment" and sq_id == ev_recv_parent:
                                recv_rec = sq_eq

                    if recv_rec:
                        emit_ev(recv_rec["parent_id"], recv_rec, curr_rec)

                elif op == "unequip_equipment":
                    eq_uid = str(act.get("eq_uid") or "0")
                    cand_inst = ev_recv_inst if ev_recv_inst != "0" else ev_curr_inst
                    if cand_inst != "0":
                        zero_record_and_children(cand_inst)
                    else:
                        target_p = ev_parent if ev_parent != "0" else (find_owned_unit_rec_id(act["unit_key"]) or "0")
                        if target_p != "0" and eq_uid != "0":
                            upsert_record(eq_uid, target_p, qty_exact=0)

                elif op == "equip_unit_ability":
                    ukey = act["unit_key"]
                    ab_uid = str(act["uid"])
                    target_sq = (
                        batch_equipped_sq_by_unit.get(ukey)
                        or (ev_recv_parent if ev_recv_parent != "0" else (ev_parent if ev_parent != "0" else "0"))
                    )
                    if target_sq != "0":
                        upsert_record(ab_uid, target_sq, qty_exact=1)

                elif op == "unequip_unit_ability":
                    ab_uid = str(act["uid"])
                    cand_inst = ev_recv_inst if ev_recv_inst != "0" else ev_curr_inst
                    if cand_inst != "0":
                        zero_record_and_children(cand_inst)
                    elif ev_parent != "0":
                        upsert_record(ab_uid, ev_parent, qty_exact=0)

                elif op == "unlock_commander_tier":
                    ckey = act["commander_key"]
                    cinfo = meta["commanders"][ckey]
                    cmd_rid = ev_recv_parent if ev_recv_parent != "0" else find_cmd_rec_id(ckey)
                    if cmd_rid:
                        tier_num = int(act["tier"])
                        already_has_tier = conn.execute(
                            "SELECT 1 FROM profile_records WHERE user_id = ? AND parent_id = ? AND item_id = ? AND quantity > 0 LIMIT 1",
                            (user_id, cmd_rid, str(act["tier_uid"])),
                        ).fetchone()
                        curr_rec = adjust_currency("commander_xp_cents", -int(act["cost"]), cmd_rid, ev_curr_inst)
                        t_rec = upsert_record(act["tier_uid"], cmd_rid, qty_exact=1)
                        # Grant authentic tier talent points onto the commander's ROOT `tp_uid` (`parent_id = '0'`)
                        # so `[profile + 0x1e8]` immediately displays & spends them in `ABILITY TREES`!
                        if not already_has_tier:
                            tp_bonus = int(cinfo.get("tp_by_tier", {}).get(str(tier_num), 0))
                            tp_uid = str(cinfo.get("tp_uid") or currencies["commander_talent_points"])
                            if tp_bonus > 0 and tp_uid != "0":
                                upsert_record(tp_uid, "0", qty_delta=tp_bonus)
                        # Auto-unlock all base commander abilities (`is_base == 1`) for tiers <= tier_num (e.g. Tier 3 & Tier 5!)
                        for t_str, ab_uids in cinfo.get("base_abilities_by_tier", {}).items():
                            if int(t_str) <= tier_num:
                                for ab_u in ab_uids:
                                    upsert_record(str(ab_u), cmd_rid, qty_exact=1)
                        emit_ev(cmd_rid, t_rec, curr_rec)

                elif op == "claim_talent_points":
                    ckey = act["commander_key"]
                    tp_uid = str(act.get("tp_uid") or meta["commanders"].get(ckey, {}).get("tp_uid") or currencies["commander_talent_points"])
                    if tp_uid != "0" and int(act["tp_amount"]) > 0:
                        tp_rec = upsert_record(tp_uid, "0", qty_delta=int(act["tp_amount"]))
                        emit_ev("0", tp_rec)

                elif op == "unlock_ability_level":
                    ckey = act.get("commander_key", "")
                    cmd_rid = ev_recv_parent if ev_recv_parent != "0" else (ev_parent if ev_parent != "0" else (find_cmd_rec_id(ckey) or "0"))
                    if cmd_rid != "0":
                        tp_uid = str(act.get("tp_uid") or meta["commanders"].get(ckey, {}).get("tp_uid") or currencies["commander_talent_points"])
                        tp_cost = int(act.get("tp_cost", 1))
                        curr_rec = None
                        if tp_cost > 0 and tp_uid != "0":
                            curr_rec = upsert_record(tp_uid, "0", qty_delta=-tp_cost)
                        ab_rec = upsert_record(act["level_uid"], cmd_rid, qty_exact=1)
                        emit_ev(cmd_rid, ab_rec, curr_rec)

                elif op == "refund_ability_level":
                    if act.get("is_base"):
                        continue
                    ckey = act.get("commander_key", "")
                    cmd_rid = ev_parent if ev_parent != "0" else (ev_recv_parent if ev_recv_parent != "0" else (find_cmd_rec_id(ckey) or "0"))
                    luid = str(act["level_uid"])
                    cand_inst = ev_curr_inst if ev_curr_inst != "0" else ev_recv_inst
                    removed = False
                    if cand_inst != "0":
                        r = conn.execute(
                            "SELECT * FROM profile_records WHERE user_id = ? AND rec_id = ? AND quantity > 0",
                            (user_id, cand_inst),
                        ).fetchone()
                        if r:
                            if cmd_rid == "0":
                                cmd_rid = str(r["parent_id"])
                            zero_record_and_children(cand_inst)
                            removed = True
                    if not removed and cmd_rid != "0":
                        r = conn.execute(
                            "SELECT rec_id FROM profile_records WHERE user_id = ? AND parent_id = ? AND item_id = ? AND quantity > 0 LIMIT 1",
                            (user_id, cmd_rid, luid),
                        ).fetchone()
                        if r:
                            zero_record_and_children(str(r["rec_id"]))
                            removed = True
                    if removed:
                        tp_uid = str(act.get("tp_uid") or meta["commanders"].get(ckey, {}).get("tp_uid") or currencies["commander_talent_points"])
                        tp_refund = int(act.get("tp_cost", 1))
                        if tp_refund > 0 and tp_uid != "0":
                            upsert_record(tp_uid, "0", qty_delta=tp_refund)

                elif op == "buy_consumable":
                    curr_rec = adjust_currency(act["currency"], -int(act["cost"]) * qty_mult, "0", ev_curr_inst)
                    target_p = ev_recv_parent if ev_recv_parent != "0" else "0"
                    c_rec = upsert_record(act["uid"], target_p, qty_delta=qty_mult)
                    emit_ev(target_p, c_rec, curr_rec)

                elif op == "refund_consumable":
                    cuid = str(act["uid"])
                    refund_amt = int(act.get("refund", 0))
                    target_row = None
                    for cand_rid in (ev_recv_inst, ev_curr_inst):
                        if cand_rid and cand_rid != "0":
                            target_row = conn.execute(
                                "SELECT * FROM profile_records WHERE user_id = ? AND rec_id = ? AND quantity > 0",
                                (user_id, cand_rid),
                            ).fetchone()
                            if target_row:
                                break
                    if not target_row and ev_parent != "0":
                        target_row = conn.execute(
                            "SELECT * FROM profile_records WHERE user_id = ? AND parent_id = ? AND item_id = ? AND quantity > 0 LIMIT 1",
                            (user_id, ev_parent, cuid),
                        ).fetchone()
                    if target_row:
                        cur_q = int(target_row["quantity"])
                        rem_q = min(cur_q, qty_mult)
                        new_q = max(0, cur_q - rem_q)
                        upsert_record(target_row["item_id"], target_row["parent_id"], qty_exact=new_q)
                        if refund_amt > 0 and rem_q > 0:
                            adjust_currency("silver_cents", refund_amt * rem_q, "0")

                elif op in ("equip_colour_pack", "unequip_colour_pack"):
                    cp_uid = str(act["uid"])
                    ukey = act["unit_key"]
                    uinfo = meta["units"].get(ukey, {})
                    if op == "equip_colour_pack":
                        # Ensure owned at root (`parent_id = 0`) and apply to root unit + active squad instances
                        upsert_record(cp_uid, "0", qty_exact=1)
                        u_root_id = find_owned_unit_rec_id(ukey)
                        targets = []
                        if ev_recv_parent != "0":
                            targets.append(ev_recv_parent)
                        if u_root_id and u_root_id not in targets:
                            targets.append(u_root_id)
                        if ukey in batch_equipped_sq_by_unit and batch_equipped_sq_by_unit[ukey] not in targets:
                            targets.append(batch_equipped_sq_by_unit[ukey])
                        for sqr in conn.execute(
                            "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id != '0' AND quantity > 0",
                            (user_id, str(uinfo.get("uid1", "0"))),
                        ).fetchall():
                            if str(sqr["rec_id"]) not in targets:
                                targets.append(str(sqr["rec_id"]))
                        for tp_id in targets:
                            upsert_record(cp_uid, tp_id, qty_exact=1)
                    else:
                        cand_inst = ev_recv_inst if ev_recv_inst != "0" else ev_curr_inst
                        if cand_inst != "0":
                            zero_record_and_children(cand_inst)
                        elif ev_parent != "0":
                            upsert_record(cp_uid, ev_parent, qty_exact=0)

                elif op == "unequip_title":
                    t_uid = str(act["uid"])
                    cand_inst = ev_recv_inst if ev_recv_inst != "0" else ev_curr_inst
                    if cand_inst != "0":
                        zero_record_and_children(cand_inst)
                    elif ev_parent != "0":
                        upsert_record(t_uid, ev_parent, qty_exact=0)

                elif op == "buy_skin":
                    curr_name = "gold_cents" if str(act["currency_id"]) == currencies["gold_cents"] else "silver_cents"
                    curr_rec = adjust_currency(curr_name, -int(act["cost"]), "0", ev_curr_inst)
                    s_rec = upsert_record(act["skin_uid"], "0", qty_exact=1)
                    cmd_rid = find_cmd_rec_id(act["commander_key"])
                    if cmd_rid:
                        upsert_record(act["skin_uid"], cmd_rid, qty_exact=1)
                    emit_ev("0", s_rec, curr_rec)

                elif op in ("equip_skin", "unequip_skin"):
                    cmd_rid = ev_recv_parent if ev_recv_parent != "0" else find_cmd_rec_id(act["commander_key"])
                    if cmd_rid:
                        if op == "equip_skin":
                            # Unequip any other skin on this commander before equipping the new one
                            cinfo_s = meta["commanders"].get(act["commander_key"], {})
                            other_skins = {
                                str(s.get("uid"))
                                for s in cinfo_s.get("skins", [])
                                if s.get("uid") and str(s.get("uid")) != str(act["skin_uid"])
                            }
                            if cinfo_s.get("default_skin_uid") and str(cinfo_s["default_skin_uid"]) != str(act["skin_uid"]):
                                other_skins.add(str(cinfo_s["default_skin_uid"]))
                            for os_uid in other_skins:
                                ex_s = conn.execute(
                                    "SELECT rec_id FROM profile_records WHERE user_id = ? AND parent_id = ? AND item_id = ? AND quantity > 0",
                                    (user_id, cmd_rid, os_uid),
                                ).fetchone()
                                if ex_s:
                                    upsert_record(os_uid, cmd_rid, qty_exact=0)
                        s_rec = upsert_record(act["skin_uid"], cmd_rid, qty_exact=1 if op == "equip_skin" else 0)
                        emit_ev(cmd_rid, s_rec)

                elif op in ("buy_colour_pack", "buy_scene", "buy_portrait"):
                    cost = int(act.get("cost", 0))
                    curr_name = str(act.get("currency") or "silver_cents")
                    if str(act.get("currency_id") or "") == currencies.get("gold_cents"):
                        curr_name = "gold_cents"
                    curr_rec = adjust_currency(curr_name, -cost, "0", ev_curr_inst) if cost > 0 else None
                    tp = ev_recv_parent if ev_recv_parent != "0" else "0"
                    b_rec = upsert_record(act["uid"], tp, qty_exact=1)
                    emit_ev(tp, b_rec, curr_rec)

                elif op == "convert_currency":
                    src_qty = int(act.get("src_qty", 100))
                    src_parent = ev_parent if act["src"] in ("commander_xp_cents", "unit_xp_cents") and ev_parent != "0" else "0"
                    adjust_currency(act["src"], -src_qty * qty_mult, src_parent, ev_curr_inst)
                    extra_c = act.get("extra_curr") or ""
                    extra_cost = int(act.get("extra_cost", 0))
                    if extra_c and extra_cost > 0:
                        adjust_currency(extra_c, -extra_cost * qty_mult, "0")
                    dst_parent = ev_recv_parent if act["dst"] in ("commander_xp_cents", "unit_xp_cents") and ev_recv_parent != "0" else "0"
                    adjust_currency(act["dst"], int(act["rate"]) * qty_mult, dst_parent)

                elif op == "buy_package":
                    # VIP / Premium Account & Shop Bundles (`packages.json`!)
                    cost = int(act.get("cost", 0)) * qty_mult
                    curr = str(act.get("currency") or "gold_cents")
                    if cost > 0:
                        adjust_currency(curr, -cost, "0", ev_curr_inst)
                    grants = act.get("grants") or {}
                    vip_mins = int(grants.get("vip_minutes", 0)) * qty_mult
                    if vip_mins > 0 and "premium_one_minute" in currencies:
                        vip_granted_mins += vip_mins
                        prem_iid = currencies["premium_one_minute"]
                        now_ms = int(time.time() * 1000)
                        prow = conn.execute(
                            "SELECT quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                            (user_id, prem_iid),
                        ).fetchone()
                        cur_exp = int(prow["quantity"]) if prow else 0
                        base_ms = max(cur_exp, now_ms)
                        new_exp = base_ms + vip_mins * 60 * 1000
                        upsert_record(prem_iid, "0", qty_exact=new_exp)
                    for cname in ("silver_cents", "gold_cents", "free_xp_cents"):
                        amt = int(grants.get(cname, 0)) * qty_mult
                        if amt > 0:
                            adjust_currency(cname, amt, "0")

            # Build strictly ordered incremental `"events"` array for `result: "ok"` (`0x10bff3f0..0x10bff772`):
            #   1. Deletions & Decreases (`old_qty > new_qty`): depth 2 -> depth 1 -> depth 0
            #   2. Creations & Increases (`new_qty > old_qty`): depth 0 -> depth 1 -> depth 2
            events_out: list[dict[str, Any]] = []
            decreases: list[tuple[str, str, str, int, int]] = []
            increases: list[tuple[str, str, str, int, int]] = []
            for rid, (iid, pid, new_q) in rec_after.items():
                _, _, old_q = rec_before[rid]
                if new_q < old_q:
                    decreases.append((rid, iid, pid, old_q, new_q))
                elif new_q > old_q:
                    increases.append((rid, iid, pid, old_q, new_q))

            # Compute exact topological tree depth (`0=root, 1=child, 2=grandchild`) so deletions ALWAYS
            # run deepest-first (`2 -> 1 -> 0`) and creations ALWAYS run shallowest-first (`0 -> 1 -> 2`)!
            parent_lookup = {
                str(r["rec_id"]): str(r["parent_id"])
                for r in conn.execute("SELECT rec_id, parent_id FROM profile_records WHERE user_id = ?", (user_id,)).fetchall()
            }
            for rid, (_, pid, _) in rec_after.items():
                parent_lookup[rid] = pid

            def rec_depth(rid: str) -> int:
                d = 0
                cur = rid
                seen_d: set[str] = set()
                while cur != "0" and cur not in seen_d and d < 8:
                    seen_d.add(cur)
                    p = parent_lookup.get(cur, "0")
                    if p == "0":
                        break
                    d += 1
                    cur = p
                return d

            decreases.sort(key=lambda x: (-rec_depth(x[0]), -int(x[2]), -int(x[0])))
            increases.sort(key=lambda x: (rec_depth(x[0]), int(x[2]), int(x[0])))

            # Pair currency/item decreases with increases into authentic combined CAPROFILE events!
            # CRITICAL (`game.dll @ 0x10e109f0..0x10e10b0f`, `commander_exp_bar::on_events`):
            #   UI listeners inspect EACH event object for BOTH `currency_quantity > 0` AND
            #   `receiving_item_id == target` (e.g. `commander_xp_cents`) in the SAME event dict!
            #   Splitting spend & reward into two separate event dicts prevents `commander_exp_bar`
            #   from setting `[+0xc0] = 1`, which skips `burn_effect` and leaves `button_xp_boost`
            #   permanently locked (`[ArenaCommanderAbilityPanel + 0x160] = 1`) after Tier II!
            # Safety rule (`0x10bff3f0..0x10bff772`):
            #   1. Non-currency structural deletions (`new_q == 0`, e.g. unequipping a squad unit)
            #      run first, deepest-first (`depth 2 -> 1 -> 0`) so child records are removed cleanly.
            #   2. Remaining decreases (currency spends) pair 1-to-1 with increases (shallowest-first,
            #      `depth 0 -> 1 -> 2`), preserving exact topological creation order!
            currency_iids = set(str(v) for v in currencies.values())
            for _ck, _ci in meta.get("commanders", {}).items():
                if _ci.get("tp_uid"):
                    currency_iids.add(str(_ci["tp_uid"]))

            structural_decreases = []
            spend_decreases = []
            for d in decreases:
                rid, iid, pid, old_q, new_q = d
                if new_q == 0 and str(iid) not in currency_iids:
                    structural_decreases.append(d)
                else:
                    spend_decreases.append(d)

            for rid, iid, pid, old_q, new_q in structural_decreases:
                events_out.append(
                    {
                        "currency_instance_id": int(rid),
                        "currency_item_id": int(iid),
                        "currency_quantity": int(old_q - new_q),
                        "parent_id": int(pid),
                        "receiving_instance_id": 0,
                        "receiving_item_id": 0,
                        "receiving_quantity": 0,
                        "source": "client",
                    }
                )

            prem_iid_str = str(currencies.get("premium_one_minute", ""))
            # If there are more spends than increases, emit excess spends first so the primary spend
            # pairs with the increase (e.g. unit_xp + free_xp fallback -> receiving item).
            while len(spend_decreases) > len(increases) and spend_decreases:
                rid, iid, pid, old_q, new_q = spend_decreases.pop(0)
                events_out.append(
                    {
                        "currency_instance_id": int(rid),
                        "currency_item_id": int(iid),
                        "currency_quantity": int(old_q - new_q),
                        "parent_id": int(pid),
                        "receiving_instance_id": 0,
                        "receiving_item_id": 0,
                        "receiving_quantity": 0,
                        "source": "client",
                    }
                )

            for idx_inc, (rid, iid, pid, old_q, new_q) in enumerate(increases):
                if prem_iid_str and str(iid) == prem_iid_str:
                    # `game.dll` purchase celebration dialog divides `receiving_quantity` by 1440 (minutes -> days!),
                    # while actual VIP expiry timestamp (ms) is updated via `"properties"` (`["premium_one_minute", 0, 0, exp_ms]`).
                    recv_qty = vip_granted_mins if vip_granted_mins > 0 else max(1, int(round((new_q - old_q) / 60000)))
                else:
                    recv_qty = int(new_q - old_q)

                if idx_inc < len(spend_decreases):
                    d_rid, d_iid, _d_pid, d_old, d_new = spend_decreases[idx_inc]
                    c_inst = int(d_rid)
                    c_item = int(d_iid)
                    c_qty = int(d_old - d_new)
                else:
                    c_inst = 0
                    c_item = 0
                    c_qty = 0

                events_out.append(
                    {
                        "currency_instance_id": c_inst,
                        "currency_item_id": c_item,
                        "currency_quantity": c_qty,
                        "parent_id": int(pid),
                        "receiving_instance_id": int(rid),
                        "receiving_item_id": int(iid),
                        "receiving_quantity": recv_qty,
                        "source": "client",
                    }
                )

            conn.execute(
                "UPDATE profiles SET next_rec_id = ?, saved = MAX(saved + 1, ?) WHERE user_id = ?",
                (next_id, int(time.time() * 1000), user_id),
            )

        return {
            "profile_records": list(deltas.values()),
            "events": events_out,
            "tokens": [],
            "active_boosters": [],
        }

    # ------------------------------------------------------------------
    # Squad Extraction for Matchmaking / Custom Battles / Battle XML
    # ------------------------------------------------------------------
    def get_commander_squad_summary(self, user_id: int, commander_key: str | None = None) -> dict[str, Any]:
        meta = get_catalog_meta()
        with _DB_LOCK, self._connect() as conn:
            prof = conn.execute("SELECT properties_json FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
            props = json.loads(prof["properties_json"] or "{}") if prof else {}
            ckey = commander_key or props.get("selected_commander") or "rom_germanicus"
            if ckey not in meta["commanders"]:
                ckey = "rom_germanicus"
            cinfo = meta["commanders"][ckey]

            cmd_row = conn.execute(
                "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                (user_id, str(cinfo["uid"])),
            ).fetchone()

            unit_by_uid1 = {str(u["uid1"]): uk for uk, u in meta["units"].items()}
            tier_by_uid = {str(tv): int(tk) for tk, tv in cinfo.get("tier_uids", {}).items() if tv and tv != "0"}

            cmd_tier = 1
            equipped_units: list[str] = []

            if cmd_row:
                children = conn.execute(
                    "SELECT item_id, data_json FROM profile_records WHERE user_id = ? AND parent_id = ? AND quantity > 0 ORDER BY CAST(rec_id AS INTEGER) ASC",
                    (user_id, str(cmd_row["rec_id"])),
                ).fetchall()
                slotted = []
                for ch in children:
                    iid = str(ch["item_id"])
                    if iid in tier_by_uid:
                        cmd_tier = max(cmd_tier, tier_by_uid[iid])
                    elif iid in unit_by_uid1:
                        slot_num = 99
                        try:
                            slot_num = int(json.loads(ch["data_json"] or "{}").get("slot", 99))
                        except Exception:
                            pass
                        slotted.append((slot_num, unit_by_uid1[iid]))
                slotted.sort(key=lambda x: x[0])
                equipped_units = [u for _, u in slotted[:3]]

            if not equipped_units:
                equipped_units = list(cinfo.get("starting_units", ["rom_pedites", "rom_pedites", "rom_pedites"]))[:3]
            while len(equipped_units) < 3:
                equipped_units.append(equipped_units[-1])

            unit_tiers = [int(meta["units"].get(u, {}).get("tier", 1)) for u in equipped_units]
            return {
                "commander_key": ckey,
                "commander_uid": int(cinfo["uid"]),
                "commander_tier": cmd_tier,
                "faction": cinfo["faction"],
                "units": equipped_units,
                "max_tier": max([cmd_tier] + unit_tiers),
            }

    def get_active_squad_records(
        self, user_id: int, commander_key: str | None = None
    ) -> tuple[int, list[list[int]]]:
        """
        Returns `(commander_tier, records)` where `records` is the exact compact 4-element
        `[parent_id, item_id, rec_id, quantity]` JSON array expected by `F2pProfile::parse`
        (`0x10bd7450`) & `F2pItem::parse_record_json` (`0x10c4e5a0`) inside
        `profile_matchmaking_details.full_squad_setup`!
        """
        meta = get_catalog_meta()
        with _DB_LOCK, self._connect() as conn:
            arow = conn.execute("SELECT display_name FROM accounts WHERE user_id = ?", (user_id,)).fetchone()
            dname = arow["display_name"] if arow else f"Commander{user_id}"
            self._heal_profile_if_needed(conn, user_id, dname)

            prof = conn.execute("SELECT properties_json FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
            props = json.loads(prof["properties_json"] or "{}") if prof else {}

            cmd_row = None
            if not commander_key and str(props.get("active_commander") or "").isdigit():
                cmd_row = conn.execute(
                    "SELECT * FROM profile_records WHERE user_id = ? AND rec_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                    (user_id, str(props["active_commander"])),
                ).fetchone()

            if not cmd_row:
                ckey = commander_key or props.get("selected_commander") or "rom_germanicus"
                if ckey not in meta["commanders"]:
                    ckey = "rom_germanicus"
                cinfo = meta["commanders"][ckey]
                cmd_row = conn.execute(
                    "SELECT * FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                    (user_id, str(cinfo["uid"])),
                ).fetchone()

            if not cmd_row:
                return 1, []

            uid_to_cmd = {str(ci["uid"]): ci for ci in meta["commanders"].values()}
            cinfo = uid_to_cmd.get(str(cmd_row["item_id"])) or meta["commanders"]["rom_germanicus"]
            tier_by_uid = {str(tv): int(tk) for tk, tv in cinfo.get("tier_uids", {}).items() if tv and tv != "0"}

            cmd_rec_id = str(cmd_row["rec_id"])
            cmd_children = conn.execute(
                "SELECT * FROM profile_records WHERE user_id = ? AND parent_id = ? AND quantity > 0 ORDER BY CAST(rec_id AS INTEGER) ASC",
                (user_id, cmd_rec_id),
            ).fetchall()

            unit_uid1_set = {str(u["uid1"]) for u in meta["units"].values() if u.get("uid1") and u["uid1"] != "0"}
            cmd_tier = 1
            child_rec_ids: list[str] = []
            equipped_unit_iids: set[str] = set()
            for ch in cmd_children:
                iid = str(ch["item_id"])
                if iid in tier_by_uid:
                    cmd_tier = max(cmd_tier, tier_by_uid[iid])
                if iid in unit_uid1_set:
                    equipped_unit_iids.add(iid)
                child_rec_ids.append(str(ch["rec_id"]))

            # `0x10becc70..0x10beccd9` links every equipped squad unit (`parent_id = cmd_rec_id`)
            # to its root unlocked unit record (`parent_id = 0`, `item_id = unit.uid1`) via `[unit + 0x68]`!
            # Without the root unit record in `full_squad_setup`, `0x10b3493b` crashes on NULL+8!
            root_extra_rows: list[sqlite3.Row] = []
            root_extra_ids: list[str] = []
            if equipped_unit_iids:
                u_ph = ",".join("?" for _ in equipped_unit_iids)
                root_extra_rows = conn.execute(
                    f"SELECT * FROM profile_records WHERE user_id = ? AND parent_id = '0' AND item_id IN ({u_ph}) AND quantity > 0 ORDER BY CAST(rec_id AS INTEGER) ASC",
                    (user_id, *equipped_unit_iids),
                ).fetchall()
                root_extra_ids = [str(r["rec_id"]) for r in root_extra_rows]

            # Include commander skin root record if present at parent_id = '0'
            skin_uid = str(cinfo.get("default_skin_uid") or "")
            if skin_uid and skin_uid != "0":
                srow = conn.execute(
                    "SELECT * FROM profile_records WHERE user_id = ? AND parent_id = '0' AND item_id = ? AND quantity > 0 LIMIT 1",
                    (user_id, skin_uid),
                ).fetchone()
                if srow:
                    root_extra_rows.append(srow)

            root_extra_children: list[sqlite3.Row] = []
            if root_extra_ids:
                r_ph = ",".join("?" for _ in root_extra_ids)
                root_extra_children = conn.execute(
                    f"SELECT * FROM profile_records WHERE user_id = ? AND parent_id IN ({r_ph}) AND quantity > 0 ORDER BY CAST(rec_id AS INTEGER) ASC",
                    (user_id, *root_extra_ids),
                ).fetchall()

            grand_children: list[sqlite3.Row] = []
            if child_rec_ids:
                placeholders = ",".join("?" for _ in child_rec_ids)
                grand_children = conn.execute(
                    f"SELECT * FROM profile_records WHERE user_id = ? AND parent_id IN ({placeholders}) AND quantity > 0 ORDER BY CAST(rec_id AS INTEGER) ASC",
                    (user_id, *child_rec_ids),
                ).fetchall()

            # Ordered strictly depth-0 -> depth-1 -> depth-2 so `0x10bd30c0` & `0x10bec480` link the full tree cleanly!
            out_records: list[list[int]] = [self._serialize_record_array(cmd_row)]
            seen_rids: set[str] = {cmd_rec_id}
            for row_group in (root_extra_rows, cmd_children, root_extra_children, grand_children):
                for r in row_group:
                    rid = str(r["rec_id"])
                    if rid not in seen_rids:
                        seen_rids.add(rid)
                        out_records.append(self._serialize_record_array(r))

            return cmd_tier, out_records

    # ------------------------------------------------------------------
    # Post-Battle Rewards (`CASA /battle_results/`), Stats, Missions & Replays
    # ------------------------------------------------------------------
    def award_battle_rewards(
        self,
        user_id: int,
        won: bool,
        commander_key: str | None = None,
        kills: int = 0,
        score: int = 0,
        damage: int = 0,
    ) -> dict[str, Any]:
        from server.missions_catalog import (
            MISSIONS_BY_KEY,
            ROLE_TO_UNIT_TYPE,
            mission_progress_delta,
        )

        full_cfg = load_server_config()
        cfg = full_cfg.get("battle_rewards", {})
        vip = self.get_vip_info(user_id)
        vip_mult = float(full_cfg.get("vip_reward_multiplier", 1.5)) if vip["active"] else 1.0

        sil = int(round(int(cfg.get("win_silver_cents" if won else "loss_silver_cents", 100000)) * vip_mult))
        uxp = int(round(int(cfg.get("win_unit_xp_cents" if won else "loss_unit_xp_cents", 30000)) * vip_mult))
        cxp = int(round(int(cfg.get("win_commander_xp_cents" if won else "loss_commander_xp_cents", 25000)) * vip_mult))
        fxp = int(round(int(cfg.get("win_free_xp_cents" if won else "loss_free_xp_cents", 10000)) * vip_mult))

        meta = get_catalog_meta()
        currencies = meta["currencies"]
        now = int(time.time())
        now_ms = int(time.time() * 1000)

        with _DB_LOCK, self._connect() as conn:
            for cname, amt in (("silver_cents", sil), ("free_xp_cents", fxp)):
                conn.execute(
                    "UPDATE profile_records SET quantity = quantity + ?, updated_at = ? WHERE user_id = ? AND item_id = ? AND parent_id = '0'",
                    (amt, now, user_id, currencies[cname]),
                )
            squad = self.get_commander_squad_summary(user_id, commander_key)
            cinfo = meta["commanders"].get(squad["commander_key"])
            squad_faction: str | None = cinfo.get("faction") if cinfo else None
            squad_tiers: set[int] = set()
            squad_unit_types: set[str] = set()
            if cinfo:
                crow = conn.execute(
                    "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                    (user_id, str(cinfo["uid"])),
                ).fetchone()
                if crow:
                    conn.execute(
                        "UPDATE profile_records SET quantity = quantity + ?, updated_at = ? WHERE user_id = ? AND item_id = ? AND parent_id = ?",
                        (cxp, now, user_id, currencies["commander_xp_cents"], str(crow["rec_id"])),
                    )
            for ukey in set(squad["units"]):
                uinfo = meta["units"].get(ukey)
                if uinfo:
                    if uinfo.get("tier") is not None:
                        squad_tiers.add(int(uinfo["tier"]))
                    if not squad_faction and uinfo.get("faction"):
                        squad_faction = str(uinfo["faction"])
                    ut = ROLE_TO_UNIT_TYPE.get(str(uinfo.get("role") or ""))
                    if ut:
                        squad_unit_types.add(ut)
                    urow = conn.execute(
                        "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                        (user_id, str(uinfo["uid1"])),
                    ).fetchone()
                    if urow:
                        conn.execute(
                            "UPDATE profile_records SET quantity = quantity + ?, updated_at = ? WHERE user_id = ? AND item_id = ? AND parent_id = ?",
                            (uxp, now, user_id, currencies["unit_xp_cents"], str(urow["rec_id"])),
                        )
            conn.execute(
                "UPDATE profiles SET saved = MAX(saved + 1, ?) WHERE user_id = ?",
                (now_ms, user_id),
            )
            # Update persistent leaderboard stats
            conn.execute(
                """
                INSERT INTO player_stats (user_id, battles, wins, losses, total_kills, total_score, mmr, updated_at)
                VALUES (?, 1, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    battles = battles + 1,
                    wins = wins + excluded.wins,
                    losses = losses + excluded.losses,
                    total_kills = total_kills + excluded.total_kills,
                    total_score = total_score + excluded.total_score,
                    mmr = MAX(100, mmr + ?),
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    1 if won else 0,
                    0 if won else 1,
                    int(kills),
                    int(score),
                    1025 if won else 985,
                    now,
                    25 if won else -15,
                ),
            )
            # Advance all matching active daily missions
            self._ensure_daily_missions_in_tx(conn, user_id)
            active_rows = conn.execute(
                "SELECT mission_key, progress, target FROM daily_missions WHERE user_id = ? AND claimed = 0",
                (user_id,),
            ).fetchall()
            for mrow in active_rows:
                mdef = MISSIONS_BY_KEY.get(mrow["mission_key"])
                if not mdef:
                    continue
                delta = mission_progress_delta(
                    mdef,
                    won=won,
                    kills=kills,
                    damage=damage,
                    unit_xp_cents=uxp,
                    free_xp_cents=fxp,
                    squad_faction=squad_faction,
                    squad_tiers=squad_tiers,
                    squad_unit_types=squad_unit_types,
                )
                if delta > 0:
                    conn.execute(
                        "UPDATE daily_missions SET progress = MIN(target, progress + ?) WHERE user_id = ? AND mission_key = ? AND claimed = 0",
                        (delta, user_id, mrow["mission_key"]),
                    )

        return {
            "silver_cents": sil,
            "unit_xp_cents": uxp,
            "commander_xp_cents": cxp,
            "free_xp_cents": fxp,
            "vip_active": vip["active"],
            "vip_multiplier": vip_mult,
        }

    # ------------------------------------------------------------------
    # Daily Missions (`/v3/missions`, `/v3/check_missions`, `/v3/claim_mission_reward`, `/v3/reroll_mission`)
    # Exact binary schema verified at `0x10c74e80` (`MISSIONS_PARSER`), `0x10c75200`, `0x10c75500`!
    # ------------------------------------------------------------------
    def _get_player_owned_tiers_and_factions_in_tx(
        self, conn: sqlite3.Connection, user_id: int
    ) -> tuple[set[int], set[str]]:
        meta = get_catalog_meta()
        rec_items = {
            str(r["item_id"])
            for r in conn.execute(
                "SELECT item_id FROM profile_records WHERE user_id = ? AND parent_id = '0' AND quantity > 0",
                (user_id,),
            ).fetchall()
        }
        owned_tiers: set[int] = set()
        owned_factions: set[str] = set()
        for cinfo in meta.get("commanders", {}).values():
            if str(cinfo.get("uid")) in rec_items and cinfo.get("faction"):
                owned_factions.add(str(cinfo["faction"]))
        for uinfo in meta.get("units", {}).values():
            if str(uinfo.get("uid1")) in rec_items:
                if uinfo.get("tier") is not None:
                    owned_tiers.add(int(uinfo["tier"]))
                if uinfo.get("faction"):
                    owned_factions.add(str(uinfo["faction"]))
        return (owned_tiers or {1}), (owned_factions or {"rom_rome", "rom_athens", "rom_arverni"})

    def _ensure_daily_missions_in_tx(
        self, conn: sqlite3.Connection, user_id: int, day_override: int | None = None
    ):
        from server.missions_catalog import MISSIONS_BY_KEY, select_daily_missions

        today = int(day_override) if day_override is not None else int(time.time() // 86400)
        rows = conn.execute(
            "SELECT mission_key, reset_day, progress, claimed, reward_package FROM daily_missions WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        legacy_set = {"mission_pb_small", "mission_wb_small", "mission_kill_small", "mission_pb_medium"}
        is_untouched_legacy = (
            bool(rows)
            and {r["mission_key"] for r in rows} == legacy_set
            and all((r["reward_package"] or "") == "" and int(r["progress"]) == 0 and int(r["claimed"]) == 0 for r in rows)
        )
        if (
            rows
            and not is_untouched_legacy
            and all(int(r["reset_day"]) == today and r["mission_key"] in MISSIONS_BY_KEY for r in rows)
        ):
            return

        owned_tiers, owned_factions = self._get_player_owned_tiers_and_factions_in_tx(conn, user_id)
        picked = select_daily_missions(user_id, today, owned_tiers=owned_tiers, owned_factions=owned_factions)

        conn.execute("DELETE FROM daily_missions WHERE user_id = ?", (user_id,))
        conn.execute(
            "UPDATE profiles SET mission_reroll_day = ?, mission_rerolls_used = 0 WHERE user_id = ?",
            (today, user_id),
        )
        for mdef in picked:
            conn.execute(
                """
                INSERT OR IGNORE INTO daily_missions
                    (user_id, mission_key, title, description, progress, target, claimed, reward_silver, reward_fxp, reset_day, reward_package)
                VALUES (?, ?, ?, ?, 0, ?, 0, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    mdef.key,
                    mdef.title_loc,
                    mdef.desc_loc,
                    mdef.target,
                    mdef.reward_silver,
                    mdef.reward_fxp,
                    today,
                    mdef.reward_package,
                ),
            )

    def get_missions_state(self, user_id: int, day_override: int | None = None) -> dict[str, Any]:
        from server.missions_catalog import reward_package_for_key

        now = int(time.time())
        today = int(day_override) if day_override is not None else (now // 86400)
        day_start = today * 86400
        day_end = day_start + 86400
        vip = self.get_vip_info(user_id)
        max_slots = 4 if vip["active"] else 3
        with _DB_LOCK, self._connect() as conn:
            self._ensure_daily_missions_in_tx(conn, user_id, day_override=today)
            rows = conn.execute(
                "SELECT * FROM daily_missions WHERE user_id = ? ORDER BY rowid ASC",
                (user_id,),
            ).fetchall()
            prow = conn.execute(
                "SELECT mission_reroll_day, mission_rerolls_used FROM profiles WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            rerolls_used = (
                int(prow["mission_rerolls_used"])
                if prow and int(prow["mission_reroll_day"]) == today
                else 0
            )
            active = []
            global_data = []
            for r in rows:
                if int(r["claimed"]):
                    continue
                if len(active) >= max_slots:
                    break
                mkey = r["mission_key"]
                rpkg = reward_package_for_key(mkey, r["reward_package"] or "")
                active.append(
                    {
                        "key": mkey,
                        "progress": int(r["progress"]),
                        "progress_target": int(r["target"]),
                    }
                )
                global_data.append(
                    {
                        "key": mkey,
                        "metadata": {
                            "reward_package": rpkg,
                        },
                        "locale_keys": {
                            "title": r["title"],
                            "description": r["description"],
                        },
                        "ts_from": day_start,
                        "ts_to": day_end,
                    }
                )
        return {
            "status": "ok",
            "result": "ok",
            "missions": active,
            "events": [],
            "new_state": {
                "mission_data": {
                    "rerolls_used": rerolls_used,
                    "num_queued": 0,
                },
                "active": active,
                "special": [],
                "mission_extras": {
                    "conf": {
                        "max_queued": 3,
                        "max_f2p": 3,
                        "max_premium": 4,
                        "max_new_per_day": 4,
                        "max_free_mission_rerolls": 1,
                        "daily_allowance_reset": day_end,
                    },
                    "global_data": global_data,
                },
            },
        }

    def claim_mission_reward(self, user_id: int, mission_key: str) -> dict[str, Any]:
        meta = get_catalog_meta()
        currencies = meta["currencies"]
        now = int(time.time())
        events: list[dict[str, Any]] = []
        saved_ts = int(time.time() * 1000)
        with _DB_LOCK, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM daily_missions WHERE user_id = ? AND mission_key = ? AND claimed = 0",
                (user_id, mission_key),
            ).fetchone()
            if row and int(row["progress"]) >= int(row["target"]):
                conn.execute(
                    "UPDATE daily_missions SET claimed = 1 WHERE user_id = ? AND mission_key = ?",
                    (user_id, mission_key),
                )
                r_sil = int(row["reward_silver"])
                r_fxp = int(row["reward_fxp"])
                if r_sil > 0:
                    conn.execute(
                        "UPDATE profile_records SET quantity = quantity + ?, updated_at = ? WHERE user_id = ? AND item_id = ? AND parent_id = '0'",
                        (r_sil, now, user_id, currencies["silver_cents"]),
                    )
                    sil_rec = conn.execute(
                        "SELECT rec_id, quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                        (user_id, currencies["silver_cents"]),
                    ).fetchone()
                    if sil_rec:
                        events.append(
                            {
                                "profile_record_id": int(sil_rec["rec_id"]),
                                "parent_id": 0,
                                "item_id": int(currencies["silver_cents"]),
                                "receiving_item_id": int(currencies["silver_cents"]),
                                "quantity": int(sil_rec["quantity"]),
                                "quantity_delta": r_sil,
                                "currency_quantity": 0,
                            }
                        )
                if r_fxp > 0:
                    conn.execute(
                        "UPDATE profile_records SET quantity = quantity + ?, updated_at = ? WHERE user_id = ? AND item_id = ? AND parent_id = '0'",
                        (r_fxp, now, user_id, currencies["free_xp_cents"]),
                    )
                    fxp_rec = conn.execute(
                        "SELECT rec_id, quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                        (user_id, currencies["free_xp_cents"]),
                    ).fetchone()
                    if fxp_rec:
                        events.append(
                            {
                                "profile_record_id": int(fxp_rec["rec_id"]),
                                "parent_id": 0,
                                "item_id": int(currencies["free_xp_cents"]),
                                "receiving_item_id": int(currencies["free_xp_cents"]),
                                "quantity": int(fxp_rec["quantity"]),
                                "quantity_delta": r_fxp,
                                "currency_quantity": 0,
                            }
                        )
                conn.execute(
                    "UPDATE profiles SET saved = MAX(saved + 1, ?) WHERE user_id = ?",
                    (saved_ts, user_id),
                )
                p_row = conn.execute("SELECT saved FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
                if p_row:
                    saved_ts = int(p_row["saved"])
        state = self.get_missions_state(user_id)
        state["saved"] = saved_ts
        state["events"] = events
        return state

    def reroll_or_cancel_mission(self, user_id: int, mission_key: str) -> dict[str, Any]:
        from server.missions_catalog import pick_reroll_replacement

        today = int(time.time() // 86400)
        with _DB_LOCK, self._connect() as conn:
            self._ensure_daily_missions_in_tx(conn, user_id, day_override=today)
            prow = conn.execute(
                "SELECT mission_reroll_day, mission_rerolls_used FROM profiles WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            rerolls_used = (
                int(prow["mission_rerolls_used"])
                if prow and int(prow["mission_reroll_day"]) == today
                else 0
            )
            target_row = conn.execute(
                "SELECT mission_key FROM daily_missions WHERE user_id = ? AND mission_key = ? AND claimed = 0",
                (user_id, mission_key),
            ).fetchone()
            if target_row and rerolls_used < 1:
                current_keys = {
                    r["mission_key"]
                    for r in conn.execute(
                        "SELECT mission_key FROM daily_missions WHERE user_id = ?",
                        (user_id,),
                    ).fetchall()
                }
                owned_tiers, owned_factions = self._get_player_owned_tiers_and_factions_in_tx(conn, user_id)
                new_def = pick_reroll_replacement(
                    user_id,
                    today,
                    old_key=mission_key,
                    current_keys=current_keys,
                    owned_tiers=owned_tiers,
                    owned_factions=owned_factions,
                    reroll_seq=rerolls_used + 1,
                )
                conn.execute(
                    "DELETE FROM daily_missions WHERE user_id = ? AND mission_key = ?",
                    (user_id, mission_key),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO daily_missions
                        (user_id, mission_key, title, description, progress, target, claimed, reward_silver, reward_fxp, reset_day, reward_package)
                    VALUES (?, ?, ?, ?, 0, ?, 0, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        new_def.key,
                        new_def.title_loc,
                        new_def.desc_loc,
                        new_def.target,
                        new_def.reward_silver,
                        new_def.reward_fxp,
                        today,
                        new_def.reward_package,
                    ),
                )
                conn.execute(
                    "UPDATE profiles SET mission_reroll_day = ?, mission_rerolls_used = ? WHERE user_id = ?",
                    (today, rerolls_used + 1, user_id),
                )
        return self.get_missions_state(user_id)

    # ------------------------------------------------------------------
    # Replays & Leaderboards (`/replay_header`, `/list_replays`, `/top_players`)
    # ------------------------------------------------------------------
    def save_replay_header(self, user_id: int, battle_id: str, header_data: dict[str, Any]) -> dict[str, Any]:
        now = int(time.time())
        with _DB_LOCK, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO replays
                    (battle_id, user_id, map_name, mode, commander_key, won, duration_s, is_favourite, header_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, COALESCE((SELECT is_favourite FROM replays WHERE battle_id = ?), 0), ?, ?)
                """,
                (
                    str(battle_id),
                    user_id,
                    str(header_data.get("map") or header_data.get("map_name") or "rubicon_territory"),
                    str(header_data.get("mode") or "territory"),
                    str(header_data.get("commander_key") or "rom_germanicus"),
                    int(bool(header_data.get("won", False))),
                    int(header_data.get("duration_s", 0)),
                    str(battle_id),
                    json.dumps(header_data),
                    now,
                ),
            )
        return {"battle_id": str(battle_id), "saved": True}

    def list_replays(self, user_id: int, favourites_only: bool = False, limit: int = 25) -> list[dict[str, Any]]:
        with _DB_LOCK, self._connect() as conn:
            if favourites_only:
                rows = conn.execute(
                    "SELECT * FROM replays WHERE user_id = ? AND is_favourite = 1 ORDER BY created_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM replays WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
            out = []
            for r in rows:
                try:
                    hdr = json.loads(r["header_json"] or "{}")
                except Exception:
                    hdr = {}
                out.append(
                    {
                        "battle_id": r["battle_id"],
                        "user_id": str(r["user_id"]),
                        "map_name": r["map_name"],
                        "mode": r["mode"],
                        "commander_key": r["commander_key"],
                        "won": bool(r["won"]),
                        "duration_s": int(r["duration_s"]),
                        "favourite": bool(r["is_favourite"]),
                        "timestamp": int(r["created_at"]),
                        "header": hdr,
                    }
                )
            return out

    def set_replay_favourite(self, user_id: int, battle_id: str, favourite: bool) -> bool:
        with _DB_LOCK, self._connect() as conn:
            conn.execute(
                "UPDATE replays SET is_favourite = ? WHERE battle_id = ? AND user_id = ?",
                (1 if favourite else 0, str(battle_id), user_id),
            )
        return favourite

    def get_top_players(self, limit: int = 50) -> list[dict[str, Any]]:
        with _DB_LOCK, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT a.user_id, a.display_name,
                       COALESCE(s.battles, 0) AS battles,
                       COALESCE(s.wins, 0) AS wins,
                       COALESCE(s.total_kills, 0) AS total_kills,
                       COALESCE(s.mmr, 1000) AS mmr
                FROM accounts a
                LEFT JOIN player_stats s ON s.user_id = a.user_id
                ORDER BY mmr DESC, wins DESC, a.user_id ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            out = []
            for rank, r in enumerate(rows, 1):
                battles = int(r["battles"])
                wins = int(r["wins"])
                win_rate = round((wins / battles) * 100.0, 1) if battles > 0 else 0.0
                avg_kills = round(int(r["total_kills"]) / battles, 1) if battles > 0 else 0.0
                out.append(
                    {
                        "rank": rank,
                        "user_id": str(r["user_id"]),
                        "mmr": int(r["mmr"]),
                        "meta": {
                            "nickname": r["display_name"],
                            "country": "GLOBAL",
                            "win_rate": win_rate,
                            "avg_kills": avg_kills,
                        },
                    }
                )
            return out

    def get_player_percentile(self, user_id: int) -> dict[str, Any]:
        with _DB_LOCK, self._connect() as conn:
            total = int(conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"]) or 1
            me = conn.execute("SELECT mmr FROM player_stats WHERE user_id = ?", (user_id,)).fetchone()
            my_mmr = int(me["mmr"]) if me else 1000
            below = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM player_stats WHERE mmr < ?", (my_mmr,)
                ).fetchone()["c"]
            )
            pct = min(99.9, max(1.0, round((below / total) * 100.0, 1)))
            return {"percentile": pct, "mmr": my_mmr, "user_id": str(user_id)}

    # ------------------------------------------------------------------
    # Friends Roster
    # ------------------------------------------------------------------
    def add_friend(self, user_id: int, friend_id: int):
        if user_id == friend_id:
            return
        with _DB_LOCK, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO friends (user_id, friend_id, status) VALUES (?, ?, 'both')",
                (user_id, friend_id),
            )
            conn.execute(
                "INSERT OR REPLACE INTO friends (user_id, friend_id, status) VALUES (?, ?, 'both')",
                (friend_id, user_id),
            )

    def remove_friend(self, user_id: int, friend_id: int):
        with _DB_LOCK, self._connect() as conn:
            conn.execute("DELETE FROM friends WHERE user_id = ? AND friend_id = ?", (user_id, friend_id))
            conn.execute("DELETE FROM friends WHERE user_id = ? AND friend_id = ?", (friend_id, user_id))

    def get_friends_list(self, user_id: int, conn: sqlite3.Connection | None = None) -> list[dict[str, Any]]:
        def _q(c: sqlite3.Connection):
            rows = c.execute(
                """
                SELECT a.user_id, a.username, a.display_name, f.status
                FROM friends f
                JOIN accounts a ON a.user_id = f.friend_id
                WHERE f.user_id = ?
                """,
                (user_id,),
            ).fetchall()
            return [
                {
                    "user_id": str(r["user_id"]),
                    "name": f"{r['display_name']}#{r['user_id']}",
                    "display_name": r["display_name"],
                    "subscription": r["status"],
                }
                for r in rows
            ]

        if conn is not None:
            return _q(conn)
        with _DB_LOCK, self._connect() as c:
            return _q(c)

    # ------------------------------------------------------------------
    # Monetization, Donations, Promo Codes & Admin Management
    # ------------------------------------------------------------------
    def find_user_by_identifier(self, identifier: str | int) -> dict[str, Any] | None:
        raw = str(identifier or "").strip()
        if not raw:
            return None
        if raw.isdigit():
            acc = self.get_account_by_id(int(raw))
            if acc:
                return acc
        return self.get_account_by_name(raw)

    def get_player_balances(self, user_id: int) -> dict[str, Any]:
        meta = get_catalog_meta()
        currencies = meta["currencies"]
        now_ms = int(time.time() * 1000)
        with _DB_LOCK, self._connect() as conn:
            rows = conn.execute(
                "SELECT item_id, quantity FROM profile_records WHERE user_id = ? AND parent_id = '0'",
                (user_id,),
            ).fetchall()
            by_item = {str(r["item_id"]): int(r["quantity"]) for r in rows}
            gold_cents = by_item.get(str(currencies["gold_cents"]), 0)
            silver_cents = by_item.get(str(currencies["silver_cents"]), 0)
            fxp_cents = by_item.get(str(currencies["free_xp_cents"]), 0)
            prem_exp = by_item.get(str(currencies.get("premium_one_minute", "")), 0)
            vip_active = prem_exp > now_ms
            vip_rem_h = round((prem_exp - now_ms) / 3600000.0, 1) if vip_active else 0.0
            return {
                "gold": gold_cents // 100,
                "silver": silver_cents // 100,
                "free_xp": fxp_cents // 100,
                "gold_cents": gold_cents,
                "silver_cents": silver_cents,
                "free_xp_cents": fxp_cents,
                "vip_active": vip_active,
                "vip_expiry_ms": prem_exp,
                "vip_remaining_hours": vip_rem_h,
            }

    def _apply_currency_grant_in_tx(
        self,
        conn: sqlite3.Connection,
        user_id: int,
        gold: int = 0,
        silver: int = 0,
        free_xp: int = 0,
        vip_days: int = 0,
    ) -> None:
        meta = get_catalog_meta()
        currencies = meta["currencies"]
        now = int(time.time())
        now_ms = int(time.time() * 1000)

        prof = conn.execute("SELECT next_rec_id FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
        if not prof:
            arow = conn.execute("SELECT display_name FROM accounts WHERE user_id = ?", (user_id,)).fetchone()
            self._provision_starter_profile(conn, user_id, arow["display_name"] if arow else f"Commander{user_id}")
            prof = conn.execute("SELECT next_rec_id FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
        next_id = int(prof["next_rec_id"])

        def _add_or_insert(item_id: str, delta: int | None = None, exact: int | None = None):
            nonlocal next_id
            row = conn.execute(
                "SELECT rec_id, quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                (user_id, str(item_id)),
            ).fetchone()
            if row:
                new_q = max(0, int(exact) if exact is not None else int(row["quantity"]) + int(delta or 0))
                conn.execute(
                    "UPDATE profile_records SET quantity = ?, updated_at = ? WHERE user_id = ? AND rec_id = ?",
                    (new_q, now, user_id, row["rec_id"]),
                )
            else:
                init_q = max(0, int(exact) if exact is not None else int(delta or 0))
                conn.execute(
                    """
                    INSERT INTO profile_records (user_id, rec_id, item_id, parent_id, quantity, data_json, created_at, updated_at)
                    VALUES (?, ?, ?, '0', ?, '', ?, ?)
                    """,
                    (user_id, str(next_id), str(item_id), init_q, now, now),
                )
                next_id += 1

        if gold:
            _add_or_insert(currencies["gold_cents"], delta=int(gold) * 100)
        if silver:
            _add_or_insert(currencies["silver_cents"], delta=int(silver) * 100)
        if free_xp:
            _add_or_insert(currencies["free_xp_cents"], delta=int(free_xp) * 100)
        if vip_days and vip_days > 0 and "premium_one_minute" in currencies:
            prem_id = str(currencies["premium_one_minute"])
            prow = conn.execute(
                "SELECT quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                (user_id, prem_id),
            ).fetchone()
            cur_exp = int(prow["quantity"]) if prow else 0
            base_ms = max(cur_exp, now_ms)
            new_exp = base_ms + int(vip_days) * 86400 * 1000
            _add_or_insert(prem_id, exact=new_exp)

        conn.execute(
            "UPDATE profiles SET next_rec_id = ?, saved = MAX(saved + 1, ?) WHERE user_id = ?",
            (next_id, now_ms, user_id),
        )

    def grant_player_rewards(
        self,
        user_id: int,
        gold: int = 0,
        silver: int = 0,
        free_xp: int = 0,
        vip_days: int = 0,
        provider: str = "admin",
        tx_id: str | None = None,
        product_id: str = "",
        amount_money: float = 0.0,
        currency: str = "RUB",
        note: str = "",
    ) -> dict[str, Any]:
        gold = int(gold or 0)
        silver = int(silver or 0)
        free_xp = int(free_xp or 0)
        vip_days = int(vip_days or 0)
        now = int(time.time())
        clean_tx = str(tx_id or "").strip() or f"{provider}_{now}_{secrets.token_hex(6)}"

        with _DB_LOCK, self._connect() as conn:
            arow = conn.execute(
                "SELECT user_id, username, display_name FROM accounts WHERE user_id = ?", (int(user_id),)
            ).fetchone()
            if not arow:
                raise ValueError(f"Игрок с ID {user_id} не найден.")

            # Idempotency check for payment gateway retries
            existing = conn.execute(
                "SELECT * FROM donations WHERE tx_id = ?", (clean_tx,)
            ).fetchone()
            if existing:
                return {
                    "already_processed": True,
                    "tx_id": clean_tx,
                    "user_id": str(existing["user_id"]),
                    "username": existing["username"],
                    "granted": {
                        "gold": int(existing["gold"]),
                        "silver": int(existing["silver"]),
                        "free_xp": int(existing["free_xp"]),
                        "vip_days": int(existing["vip_days"]),
                    },
                    "balances": self.get_player_balances(int(existing["user_id"])),
                }

            self._apply_currency_grant_in_tx(
                conn,
                int(user_id),
                gold=gold,
                silver=silver,
                free_xp=free_xp,
                vip_days=vip_days,
            )
            conn.execute(
                """
                INSERT INTO donations
                    (tx_id, user_id, username, provider, product_id, amount_money, currency, gold, silver, free_xp, vip_days, note, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?)
                """,
                (
                    clean_tx,
                    int(user_id),
                    arow["username"],
                    str(provider),
                    str(product_id),
                    float(amount_money or 0.0),
                    str(currency or "RUB"),
                    gold,
                    silver,
                    free_xp,
                    vip_days,
                    str(note or ""),
                    now,
                ),
            )

        return {
            "already_processed": False,
            "tx_id": clean_tx,
            "user_id": str(user_id),
            "username": arow["username"],
            "granted": {
                "gold": gold,
                "silver": silver,
                "free_xp": free_xp,
                "vip_days": vip_days,
            },
            "balances": self.get_player_balances(int(user_id)),
        }

    def create_promo_code(
        self,
        code: str,
        gold: int = 0,
        silver: int = 0,
        free_xp: int = 0,
        vip_days: int = 0,
        max_uses: int = 100,
        expires_at: int = 0,
        description: str = "",
    ) -> dict[str, Any]:
        clean = str(code or "").strip().upper()
        if len(clean) < 3 or len(clean) > 40:
            raise ValueError("Промокод должен быть от 3 до 40 символов.")
        now = int(time.time())
        with _DB_LOCK, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO promo_codes
                    (code, description, gold, silver, free_xp, vip_days, max_uses, used_count, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, COALESCE((SELECT used_count FROM promo_codes WHERE code = ?), 0), ?, ?)
                """,
                (
                    clean,
                    str(description or ""),
                    max(0, int(gold or 0)),
                    max(0, int(silver or 0)),
                    max(0, int(free_xp or 0)),
                    max(0, int(vip_days or 0)),
                    max(0, int(max_uses or 0)),
                    clean,
                    max(0, int(expires_at or 0)),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM promo_codes WHERE code = ?", (clean,)).fetchone()
            return dict(row)

    def list_promo_codes(self) -> list[dict[str, Any]]:
        with _DB_LOCK, self._connect() as conn:
            rows = conn.execute("SELECT * FROM promo_codes ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def delete_promo_code(self, code: str) -> bool:
        clean = str(code or "").strip().upper()
        with _DB_LOCK, self._connect() as conn:
            cur = conn.execute("DELETE FROM promo_codes WHERE code = ?", (clean,))
            conn.execute("DELETE FROM promo_redemptions WHERE code = ?", (clean,))
            return cur.rowcount > 0

    def redeem_promo_code(self, user_id: int, code: str) -> dict[str, Any]:
        clean = str(code or "").strip().upper()
        if not clean:
            raise ValueError("Введите промокод.")
        now = int(time.time())
        with _DB_LOCK, self._connect() as conn:
            prow = conn.execute("SELECT * FROM promo_codes WHERE code = ?", (clean,)).fetchone()
            if not prow:
                raise ValueError("Промокод не найден.")
            if int(prow["expires_at"]) > 0 and now > int(prow["expires_at"]):
                raise ValueError("Срок действия промокода истёк.")
            if int(prow["max_uses"]) > 0 and int(prow["used_count"]) >= int(prow["max_uses"]):
                raise ValueError("Лимит активаций промокода исчерпан.")
            already = conn.execute(
                "SELECT 1 FROM promo_redemptions WHERE code = ? AND user_id = ?",
                (clean, int(user_id)),
            ).fetchone()
            if already:
                raise ValueError("Вы уже активировали этот промокод.")

            arow = conn.execute("SELECT username FROM accounts WHERE user_id = ?", (int(user_id),)).fetchone()
            if not arow:
                raise ValueError("Аккаунт не найден.")

            gold = int(prow["gold"])
            silver = int(prow["silver"])
            free_xp = int(prow["free_xp"])
            vip_days = int(prow["vip_days"])

            conn.execute(
                "INSERT INTO promo_redemptions (code, user_id, redeemed_at) VALUES (?, ?, ?)",
                (clean, int(user_id), now),
            )
            conn.execute(
                "UPDATE promo_codes SET used_count = used_count + 1 WHERE code = ?",
                (clean,),
            )
            self._apply_currency_grant_in_tx(
                conn,
                int(user_id),
                gold=gold,
                silver=silver,
                free_xp=free_xp,
                vip_days=vip_days,
            )
            tx_id = f"promo_{clean}_{user_id}_{now}"
            conn.execute(
                """
                INSERT OR IGNORE INTO donations
                    (tx_id, user_id, username, provider, product_id, amount_money, currency, gold, silver, free_xp, vip_days, note, status, created_at)
                VALUES (?, ?, ?, 'promo', ?, 0, 'PROMO', ?, ?, ?, ?, ?, 'completed', ?)
                """,
                (
                    tx_id,
                    int(user_id),
                    arow["username"],
                    clean,
                    gold,
                    silver,
                    free_xp,
                    vip_days,
                    prow["description"] or f"Промокод {clean}",
                    now,
                ),
            )

        return {
            "code": clean,
            "user_id": str(user_id),
            "granted": {
                "gold": gold,
                "silver": silver,
                "free_xp": free_xp,
                "vip_days": vip_days,
            },
            "balances": self.get_player_balances(int(user_id)),
        }

    def list_players_admin(self, search: str = "", limit: int = 150, filt: str = "all") -> list[dict[str, Any]]:
        meta = get_catalog_meta()
        currencies = meta["currencies"]
        now_ms = int(time.time() * 1000)
        now_s = int(time.time())
        q = str(search or "").strip()
        filt_l = str(filt or "all").lower()
        with _DB_LOCK, self._connect() as conn:
            where = []
            params: list[Any] = []
            if q:
                like = f"%{q}%"
                where.append("(a.username LIKE ? OR a.display_name LIKE ? OR CAST(a.user_id AS TEXT) = ?)")
                params.extend([like, like, q])
            if filt_l == "banned":
                where.append("a.is_banned = 1 AND (a.ban_until = 0 OR a.ban_until > ?)")
                params.append(now_s)
            elif filt_l == "staff":
                where.append("a.role IN ('admin', 'moderator')")
            w_sql = ("WHERE " + " AND ".join(where)) if where else ""
            params.append(limit)
            rows = conn.execute(
                f"""
                SELECT a.user_id, a.username, a.display_name, a.created_at, a.last_login,
                       a.is_banned, a.ban_reason, a.ban_until, a.role, a.admin_notes,
                       COALESCE(s.battles, 0) AS battles,
                       COALESCE(s.wins, 0) AS wins,
                       COALESCE(s.losses, 0) AS losses,
                       COALESCE(s.total_kills, 0) AS total_kills,
                       COALESCE(s.mmr, 1000) AS mmr
                FROM accounts a
                LEFT JOIN player_stats s ON s.user_id = a.user_id
                {w_sql}
                ORDER BY a.last_login DESC, a.user_id ASC
                LIMIT ?
                """,
                params,
            ).fetchall()

            gold_id = str(currencies["gold_cents"])
            sil_id = str(currencies["silver_cents"])
            fxp_id = str(currencies["free_xp_cents"])
            prem_id = str(currencies.get("premium_one_minute", ""))
            plvl_id = str(currencies.get("player_level_cents", ""))
            cmd_uids = {str(v["uid"]) for v in meta["commanders"].values()}
            unit_uids = {str(v["uid1"]) for v in meta["units"].values()}

            out = []
            for r in rows:
                uid = int(r["user_id"])
                c_rows = conn.execute(
                    "SELECT item_id, quantity FROM profile_records WHERE user_id = ? AND parent_id = '0' AND quantity > 0",
                    (uid,),
                ).fetchall()
                cmap = {str(cr["item_id"]): int(cr["quantity"]) for cr in c_rows}
                prem_exp = cmap.get(prem_id, 0)
                vip_active = prem_exp > now_ms
                vip_rem_h = round((prem_exp - now_ms) / 3600000.0, 1) if vip_active else 0.0
                if filt_l == "vip" and not vip_active:
                    continue
                is_banned = bool(int(r["is_banned"] or 0))
                ban_until = int(r["ban_until"] or 0)
                if is_banned and ban_until > 0 and now_s >= ban_until:
                    is_banned = False
                plvl = max(1, cmap.get(plvl_id, 100) // 100)
                owned_cmds = sum(1 for iid in cmap if iid in cmd_uids)
                owned_units = sum(1 for iid in cmap if iid in unit_uids)
                out.append(
                    {
                        "user_id": str(uid),
                        "username": r["username"],
                        "display_name": r["display_name"],
                        "role": r["role"] or "player",
                        "is_banned": is_banned,
                        "ban_reason": r["ban_reason"] or "",
                        "ban_until": ban_until,
                        "admin_notes": r["admin_notes"] or "",
                        "created_at": int(r["created_at"]),
                        "last_login": int(r["last_login"]),
                        "battles": int(r["battles"]),
                        "wins": int(r["wins"]),
                        "losses": int(r["losses"]),
                        "total_kills": int(r["total_kills"]),
                        "mmr": int(r["mmr"]),
                        "player_level": plvl,
                        "owned_commanders": owned_cmds,
                        "owned_units": owned_units,
                        "gold": cmap.get(gold_id, 0) // 100,
                        "silver": cmap.get(sil_id, 0) // 100,
                        "free_xp": cmap.get(fxp_id, 0) // 100,
                        "vip_active": vip_active,
                        "vip_remaining_hours": vip_rem_h,
                    }
                )
            return out

    # ------------------------------------------------------------------
    # Admin Panel v2: Moderation, Audit, Deep Profile/Inventory & News
    # ------------------------------------------------------------------
    def log_admin_action(self, action: str, target: str = "", details: dict | None = None, ip: str = "") -> None:
        try:
            with _DB_LOCK, self._connect() as conn:
                conn.execute(
                    "INSERT INTO admin_audit_log (action, target, details_json, ip, created_at) VALUES (?, ?, ?, ?, ?)",
                    (str(action), str(target), json.dumps(details or {}, ensure_ascii=False), str(ip or ""), int(time.time())),
                )
        except Exception:
            pass

    def get_admin_audit_log(self, limit: int = 200) -> list[dict[str, Any]]:
        with _DB_LOCK, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM admin_audit_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["details"] = json.loads(d.pop("details_json") or "{}")
                except Exception:
                    d["details"] = {}
                out.append(d)
            return out

    def check_ban_status(self, user_id: int) -> dict[str, Any]:
        now = int(time.time())
        with _DB_LOCK, self._connect() as conn:
            row = conn.execute(
                "SELECT is_banned, ban_reason, ban_until FROM accounts WHERE user_id = ?", (int(user_id),)
            ).fetchone()
            if not row:
                return {"is_banned": False, "ban_reason": "", "ban_until": 0}
            is_b = bool(int(row["is_banned"] or 0))
            bu = int(row["ban_until"] or 0)
            if is_b and bu > 0 and now >= bu:
                conn.execute(
                    "UPDATE accounts SET is_banned = 0, ban_reason = '', ban_until = 0 WHERE user_id = ?",
                    (int(user_id),),
                )
                return {"is_banned": False, "ban_reason": "", "ban_until": 0}
            return {"is_banned": is_b, "ban_reason": row["ban_reason"] or "", "ban_until": bu}

    def ban_account(self, user_id: int, reason: str = "", duration_hours: float = 0.0) -> dict[str, Any]:
        uid = int(user_id)
        now = int(time.time())
        ban_until = int(now + float(duration_hours) * 3600) if float(duration_hours or 0) > 0 else 0
        with _DB_LOCK, self._connect() as conn:
            acc = conn.execute("SELECT user_id, username FROM accounts WHERE user_id = ?", (uid,)).fetchone()
            if not acc:
                raise ValueError(f"Аккаунт {uid} не найден.")
            conn.execute(
                "UPDATE accounts SET is_banned = 1, ban_reason = ?, ban_until = ? WHERE user_id = ?",
                (str(reason or "Заблокирован администратором"), ban_until, uid),
            )
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
            return {
                "user_id": str(uid),
                "username": acc["username"],
                "is_banned": True,
                "ban_reason": str(reason or "Заблокирован администратором"),
                "ban_until": ban_until,
            }

    def unban_account(self, user_id: int) -> dict[str, Any]:
        uid = int(user_id)
        with _DB_LOCK, self._connect() as conn:
            acc = conn.execute("SELECT user_id, username FROM accounts WHERE user_id = ?", (uid,)).fetchone()
            if not acc:
                raise ValueError(f"Аккаунт {uid} не найден.")
            conn.execute(
                "UPDATE accounts SET is_banned = 0, ban_reason = '', ban_until = 0 WHERE user_id = ?",
                (uid,),
            )
            return {"user_id": str(uid), "username": acc["username"], "is_banned": False}

    def revoke_user_sessions(self, user_id: int) -> int:
        with _DB_LOCK, self._connect() as conn:
            cur = conn.execute("DELETE FROM sessions WHERE user_id = ?", (int(user_id),))
            return int(cur.rowcount)

    def delete_account(self, user_id: int) -> dict[str, Any]:
        uid = int(user_id)
        with _DB_LOCK, self._connect() as conn:
            acc = conn.execute("SELECT user_id, username FROM accounts WHERE user_id = ?", (uid,)).fetchone()
            if not acc:
                raise ValueError(f"Аккаунт {uid} не найден.")
            uname = acc["username"]
            for tbl in (
                "sessions",
                "profile_records",
                "profiles",
                "player_stats",
                "daily_missions",
                "battle_results",
                "replays",
                "promo_redemptions",
            ):
                conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM friends WHERE user_id = ? OR friend_id = ?", (uid, uid))
            conn.execute("DELETE FROM accounts WHERE user_id = ?", (uid,))
        # Clean S3 user-storage blob directory if present
        s3_dir = os.path.join(os.path.dirname(self.db_path), "s3_storage", "user-storage", str(uid))
        if os.path.isdir(s3_dir):
            import shutil as _sh
            _sh.rmtree(s3_dir, ignore_errors=True)
        return {"deleted": True, "user_id": str(uid), "username": uname}

    def reset_account_password(self, user_id: int, new_password: str) -> dict[str, Any]:
        pw = str(new_password or "").strip()
        if len(pw) < 3:
            raise ValueError("Пароль должен быть не короче 3 символов.")
        uid = int(user_id)
        with _DB_LOCK, self._connect() as conn:
            acc = conn.execute("SELECT user_id, username FROM accounts WHERE user_id = ?", (uid,)).fetchone()
            if not acc:
                raise ValueError(f"Аккаунт {uid} не найден.")
            conn.execute("UPDATE accounts SET password_hash = ? WHERE user_id = ?", (_hash_password(pw), uid))
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
            return {"user_id": str(uid), "username": acc["username"], "password_updated": True}

    def create_account_admin(
        self,
        username: str,
        password: str,
        display_name: str = "",
        role: str = "player",
        gold: int | None = None,
        silver: int | None = None,
        free_xp: int | None = None,
        vip_days: int | None = None,
    ) -> dict[str, Any]:
        res = self.register_account(username, password)
        uid = int(res["user_id"])
        clean_role = role if role in ("player", "vip", "moderator", "admin") else "player"
        with _DB_LOCK, self._connect() as conn:
            dname = (display_name or username).strip() or username
            conn.execute(
                "UPDATE accounts SET display_name = ?, role = ? WHERE user_id = ?",
                (dname, clean_role, uid),
            )
            conn.execute("UPDATE profiles SET name = ? WHERE user_id = ?", (dname, uid))
        if any(v is not None for v in (gold, silver, free_xp, vip_days)):
            self.update_player_admin(
                uid,
                set_gold=gold,
                set_silver=silver,
                set_free_xp=free_xp,
                set_vip_days=vip_days,
            )
        return self.get_player_detail_admin(uid)

    def get_player_detail_admin(self, user_id: int) -> dict[str, Any]:
        uid = int(user_id)
        meta = get_catalog_meta()
        currencies = meta["currencies"]
        now_ms = int(time.time() * 1000)
        now_s = int(time.time())

        with _DB_LOCK, self._connect() as conn:
            acc = conn.execute("SELECT * FROM accounts WHERE user_id = ?", (uid,)).fetchone()
            if not acc:
                raise ValueError(f"Аккаунт {uid} не найден.")
            prof = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (uid,)).fetchone()
            if not prof:
                self._provision_starter_profile(conn, uid, acc["display_name"])
                prof = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (uid,)).fetchone()
            stats = conn.execute("SELECT * FROM player_stats WHERE user_id = ?", (uid,)).fetchone()
            all_recs = conn.execute(
                "SELECT rec_id, item_id, parent_id, quantity FROM profile_records WHERE user_id = ? AND quantity > 0",
                (uid,),
            ).fetchall()
            don_rows = conn.execute(
                "SELECT * FROM donations WHERE user_id = ? ORDER BY created_at DESC LIMIT 30",
                (uid,),
            ).fetchall()

        root_by_item: dict[str, tuple[str, int]] = {}
        children_by_parent: dict[str, dict[str, int]] = {}
        for r in all_recs:
            pid = str(r["parent_id"])
            iid = str(r["item_id"])
            q = int(r["quantity"])
            if pid == "0":
                root_by_item[iid] = (str(r["rec_id"]), q)
            else:
                children_by_parent.setdefault(pid, {})[iid] = q

        gold_id = str(currencies["gold_cents"])
        sil_id = str(currencies["silver_cents"])
        fxp_id = str(currencies["free_xp_cents"])
        prem_id = str(currencies.get("premium_one_minute", ""))
        plvl_id = str(currencies.get("player_level_cents", ""))
        cxp_id = str(currencies["commander_xp_cents"])
        uxp_id = str(currencies["unit_xp_cents"])

        prem_exp = root_by_item.get(prem_id, ("", 0))[1]
        vip_active = prem_exp > now_ms
        vip_rem_h = round((prem_exp - now_ms) / 3600000.0, 1) if vip_active else 0.0
        player_level = max(1, root_by_item.get(plvl_id, ("", 100))[1] // 100)

        # Commanders snapshot (all 25)
        commanders_out = []
        for ckey, cinfo in sorted(meta["commanders"].items(), key=lambda kv: (kv[1].get("faction", ""), kv[0])):
            cuid = str(cinfo["uid"])
            tp_uid = str(cinfo.get("tp_uid") or "")
            owned = cuid in root_by_item
            rec_id = root_by_item[cuid][0] if owned else ""
            ch = children_by_parent.get(rec_id, {}) if rec_id else {}
            tier = 0
            if owned:
                tier = 1
                for t_str, t_uid in cinfo.get("tier_uids", {}).items():
                    if str(t_uid) in ch:
                        tier = max(tier, int(t_str))
            cmd_xp = ch.get(cxp_id, 0) // 100
            tp = root_by_item.get(tp_uid, ("", 0))[1] if tp_uid else 0
            commanders_out.append(
                {
                    "key": ckey,
                    "faction": cinfo.get("faction", ""),
                    "owned": owned,
                    "rec_id": rec_id,
                    "tier": tier,
                    "commander_xp": cmd_xp,
                    "talent_points": tp,
                }
            )

        # Units snapshot (all 317)
        units_out = []
        for ukey, uinfo in sorted(meta["units"].items(), key=lambda kv: (kv[1].get("faction", ""), int(kv[1].get("tier", 1)), kv[0])):
            uid1 = str(uinfo["uid1"])
            owned = uid1 in root_by_item
            rec_id = root_by_item[uid1][0] if owned else ""
            ch = children_by_parent.get(rec_id, {}) if rec_id else {}
            uxp = ch.get(uxp_id, 0) // 100
            units_out.append(
                {
                    "key": ukey,
                    "faction": uinfo.get("faction", ""),
                    "tier": int(uinfo.get("tier", 1)),
                    "is_premium": bool(uinfo.get("is_premium", False)),
                    "owned": owned,
                    "rec_id": rec_id,
                    "unit_xp": uxp,
                }
            )

        is_banned = bool(int(acc["is_banned"] or 0))
        ban_until = int(acc["ban_until"] or 0)
        if is_banned and ban_until > 0 and now_s >= ban_until:
            is_banned = False

        props = json.loads(prof["properties_json"] or "{}") if prof else {}
        return {
            "user_id": str(uid),
            "username": acc["username"],
            "display_name": acc["display_name"],
            "role": acc["role"] or "player",
            "is_banned": is_banned,
            "ban_reason": acc["ban_reason"] or "",
            "ban_until": ban_until,
            "admin_notes": acc["admin_notes"] or "",
            "created_at": int(acc["created_at"]),
            "last_login": int(acc["last_login"]),
            "player_level": player_level,
            "balances": {
                "gold": root_by_item.get(gold_id, ("", 0))[1] // 100,
                "silver": root_by_item.get(sil_id, ("", 0))[1] // 100,
                "free_xp": root_by_item.get(fxp_id, ("", 0))[1] // 100,
                "vip_active": vip_active,
                "vip_expiry_ms": prem_exp,
                "vip_remaining_hours": vip_rem_h,
            },
            "stats": {
                "battles": int(stats["battles"]) if stats else 0,
                "wins": int(stats["wins"]) if stats else 0,
                "losses": int(stats["losses"]) if stats else 0,
                "total_kills": int(stats["total_kills"]) if stats else 0,
                "total_score": int(stats["total_score"]) if stats else 0,
                "mmr": int(stats["mmr"]) if stats else 1000,
            },
            "properties": props,
            "total_records": len(all_recs),
            "commanders": commanders_out,
            "units": units_out,
            "recent_donations": [dict(d) for d in don_rows],
        }

    def update_player_admin(
        self,
        user_id: int,
        display_name: str | None = None,
        role: str | None = None,
        admin_notes: str | None = None,
        set_gold: int | None = None,
        set_silver: int | None = None,
        set_free_xp: int | None = None,
        set_vip_days: float | None = None,
        clear_vip: bool = False,
        delta_gold: int = 0,
        delta_silver: int = 0,
        delta_free_xp: int = 0,
        delta_vip_days: float = 0.0,
        player_level: int | None = None,
        stats: dict[str, Any] | None = None,
        note: str = "Редактирование в Админке v2",
    ) -> dict[str, Any]:
        uid = int(user_id)
        meta = get_catalog_meta()
        currencies = meta["currencies"]
        now = int(time.time())
        now_ms = int(time.time() * 1000)

        with _DB_LOCK, self._connect() as conn:
            acc = conn.execute("SELECT * FROM accounts WHERE user_id = ?", (uid,)).fetchone()
            if not acc:
                raise ValueError(f"Аккаунт {uid} не найден.")
            prof = conn.execute("SELECT next_rec_id FROM profiles WHERE user_id = ?", (uid,)).fetchone()
            if not prof:
                self._provision_starter_profile(conn, uid, acc["display_name"])
                prof = conn.execute("SELECT next_rec_id FROM profiles WHERE user_id = ?", (uid,)).fetchone()
            next_id = int(prof["next_rec_id"])

            if display_name is not None and display_name.strip():
                dn = display_name.strip()[:32]
                conn.execute("UPDATE accounts SET display_name = ? WHERE user_id = ?", (dn, uid))
                conn.execute("UPDATE profiles SET name = ? WHERE user_id = ?", (dn, uid))
            if role is not None and role in ("player", "vip", "moderator", "admin"):
                conn.execute("UPDATE accounts SET role = ? WHERE user_id = ?", (role, uid))
            if admin_notes is not None:
                conn.execute("UPDATE accounts SET admin_notes = ? WHERE user_id = ?", (str(admin_notes), uid))

            def _upsert_root(item_id: str, delta: int | None = None, exact: int | None = None):
                nonlocal next_id
                row = conn.execute(
                    "SELECT rec_id, quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                    (uid, str(item_id)),
                ).fetchone()
                if row:
                    new_q = max(0, int(exact) if exact is not None else int(row["quantity"]) + int(delta or 0))
                    conn.execute(
                        "UPDATE profile_records SET quantity = ?, updated_at = ? WHERE user_id = ? AND rec_id = ?",
                        (new_q, now, uid, row["rec_id"]),
                    )
                else:
                    init_q = max(0, int(exact) if exact is not None else int(delta or 0))
                    conn.execute(
                        """
                        INSERT INTO profile_records (user_id, rec_id, item_id, parent_id, quantity, data_json, created_at, updated_at)
                        VALUES (?, ?, ?, '0', ?, '', ?, ?)
                        """,
                        (uid, str(next_id), str(item_id), init_q, now, now),
                    )
                    next_id += 1

            # Exact resource setters
            if set_gold is not None:
                _upsert_root(currencies["gold_cents"], exact=max(0, int(set_gold)) * 100)
            if set_silver is not None:
                _upsert_root(currencies["silver_cents"], exact=max(0, int(set_silver)) * 100)
            if set_free_xp is not None:
                _upsert_root(currencies["free_xp_cents"], exact=max(0, int(set_free_xp)) * 100)

            # Relative resource +/- adjustments (supports negative values to remove resources!)
            if delta_gold:
                _upsert_root(currencies["gold_cents"], delta=int(delta_gold) * 100)
            if delta_silver:
                _upsert_root(currencies["silver_cents"], delta=int(delta_silver) * 100)
            if delta_free_xp:
                _upsert_root(currencies["free_xp_cents"], delta=int(delta_free_xp) * 100)

            # VIP controls (clear, set exact days from now, or add/remove days)
            prem_id = str(currencies.get("premium_one_minute", ""))
            if prem_id:
                if clear_vip:
                    _upsert_root(prem_id, exact=0)
                elif set_vip_days is not None:
                    d = float(set_vip_days)
                    _upsert_root(prem_id, exact=(int(now_ms + d * 86400 * 1000) if d > 0 else 0))
                elif delta_vip_days:
                    prow = conn.execute(
                        "SELECT quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                        (uid, prem_id),
                    ).fetchone()
                    cur_exp = int(prow["quantity"]) if prow else 0
                    base_ms = max(cur_exp, now_ms) if delta_vip_days > 0 else cur_exp
                    new_exp = max(0, int(base_ms + float(delta_vip_days) * 86400 * 1000))
                    if new_exp <= now_ms:
                        new_exp = 0
                    _upsert_root(prem_id, exact=new_exp)

            # Player Level (`1..500`) -> `player_level_cents` + `arena_player_levels` cat 15!
            if player_level is not None:
                lvl = max(1, min(500, int(player_level)))
                _upsert_root(currencies["player_level_cents"], exact=lvl * 100)
                plvls = meta.get("player_levels") or {}
                lvl_entry = plvls.get(str(lvl))
                if lvl_entry and lvl_entry.get("uid"):
                    # Clear other level cat-15 records above `lvl` and ensure `1` and `lvl` exist
                    all_lvl_uids = {str(v["uid"]) for k, v in plvls.items() if int(k) != lvl and int(k) != 1}
                    if all_lvl_uids:
                        # Zero out any previously owned level badge except level 1 and target level
                        existing_lvls = conn.execute(
                            "SELECT rec_id, item_id FROM profile_records WHERE user_id = ? AND parent_id = '0' AND quantity > 0",
                            (uid,),
                        ).fetchall()
                        for el in existing_lvls:
                            if str(el["item_id"]) in all_lvl_uids:
                                conn.execute(
                                    "UPDATE profile_records SET quantity = 0, updated_at = ? WHERE user_id = ? AND rec_id = ?",
                                    (now, uid, el["rec_id"]),
                                )
                    _upsert_root(str(lvl_entry["uid"]), exact=1)

            # Stats editing (`battles`, `wins`, `losses`, `total_kills`, `total_score`, `mmr`)
            if isinstance(stats, dict):
                conn.execute("INSERT OR IGNORE INTO player_stats (user_id, updated_at) VALUES (?, ?)", (uid, now))
                allowed_s = ("battles", "wins", "losses", "total_kills", "total_score", "mmr")
                sets, vals = [], []
                for k in allowed_s:
                    if k in stats and stats[k] is not None:
                        sets.append(f"{k} = ?")
                        vals.append(max(0, int(stats[k])))
                if sets:
                    sets.append("updated_at = ?")
                    vals.extend([now, uid])
                    conn.execute(f"UPDATE player_stats SET {', '.join(sets)} WHERE user_id = ?", vals)

            conn.execute(
                "UPDATE profiles SET next_rec_id = ?, saved = MAX(saved + 1, ?) WHERE user_id = ?",
                (next_id, now_ms, uid),
            )

            # Record delta changes in donations log for traceability
            if any((delta_gold, delta_silver, delta_free_xp, delta_vip_days)):
                conn.execute(
                    """
                    INSERT INTO donations
                        (tx_id, user_id, username, provider, product_id, amount_money, currency, gold, silver, free_xp, vip_days, note, status, created_at)
                    VALUES (?, ?, ?, 'admin_v2', 'manual_adjust', 0, 'ADMIN', ?, ?, ?, ?, ?, 'completed', ?)
                    """,
                    (
                        f"adm2_{uid}_{now}_{secrets.token_hex(4)}",
                        uid,
                        acc["username"],
                        int(delta_gold or 0),
                        int(delta_silver or 0),
                        int(delta_free_xp or 0),
                        int(delta_vip_days or 0),
                        str(note or ""),
                        now,
                    ),
                )

        return self.get_player_detail_admin(uid)

    def admin_modify_commander(
        self,
        user_id: int,
        commander_key: str,
        action: str = "update",
        tier: int | None = None,
        talent_points: int | None = None,
        commander_xp: int | None = None,
    ) -> dict[str, Any]:
        uid = int(user_id)
        meta = get_catalog_meta()
        cinfo = meta["commanders"].get(commander_key)
        if not cinfo:
            raise ValueError(f"Полководец не найден: {commander_key}")
        currencies = meta["currencies"]
        now = int(time.time())
        now_ms = int(time.time() * 1000)
        cuid = str(cinfo["uid"])
        tp_uid = str(cinfo.get("tp_uid") or currencies["commander_talent_points"])

        with _DB_LOCK, self._connect() as conn:
            prof = conn.execute("SELECT next_rec_id, properties_json FROM profiles WHERE user_id = ?", (uid,)).fetchone()
            if not prof:
                raise ValueError(f"Профиль игрока {uid} не найден.")
            state = {"next_id": int(prof["next_rec_id"]), "now": now}

            def _upsert_rec(item_id: str, parent_id: str, exact_qty: int) -> str:
                row = conn.execute(
                    "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = ? LIMIT 1",
                    (uid, str(item_id), str(parent_id)),
                ).fetchone()
                if row:
                    conn.execute(
                        "UPDATE profile_records SET quantity = ?, updated_at = ? WHERE user_id = ? AND rec_id = ?",
                        (max(0, int(exact_qty)), now, uid, row["rec_id"]),
                    )
                    return str(row["rec_id"])
                rid = self._alloc_id(state)
                conn.execute(
                    """
                    INSERT INTO profile_records (user_id, rec_id, item_id, parent_id, quantity, data_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, '', ?, ?)
                    """,
                    (uid, rid, str(item_id), str(parent_id), max(0, int(exact_qty)), now, now),
                )
                return rid

            cmd_row = conn.execute(
                "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                (uid, cuid),
            ).fetchone()

            if action == "revoke":
                if commander_key == "rom_germanicus":
                    raise ValueError("Нельзя удалить базового полководца Germanicus (он обязателен для ангара).")
                if cmd_row:
                    crid = str(cmd_row["rec_id"])
                    # Zero commander + all its children (and squad children!)
                    ch_rows = conn.execute(
                        "SELECT rec_id FROM profile_records WHERE user_id = ? AND parent_id = ?",
                        (uid, crid),
                    ).fetchall()
                    for ch in ch_rows:
                        conn.execute(
                            "UPDATE profile_records SET quantity = 0, updated_at = ? WHERE user_id = ? AND parent_id = ?",
                            (now, uid, ch["rec_id"]),
                        )
                    conn.execute(
                        "UPDATE profile_records SET quantity = 0, updated_at = ? WHERE user_id = ? AND (rec_id = ? OR parent_id = ?)",
                        (now, uid, crid, crid),
                    )
                    props = json.loads(prof["properties_json"] or "{}")
                    if str(props.get("active_commander") or "") == crid:
                        germ = conn.execute(
                            "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' AND quantity > 0 LIMIT 1",
                            (uid, str(meta["commanders"]["rom_germanicus"]["uid"])),
                        ).fetchone()
                        if germ:
                            props["active_commander"] = str(germ["rec_id"])
                            conn.execute(
                                "UPDATE profiles SET properties_json = ? WHERE user_id = ?",
                                (json.dumps(props), uid),
                            )
            else:
                # Ensure commander is provisioned if granting or updating an unowned commander
                if not cmd_row:
                    owned_u_rows = conn.execute(
                        "SELECT item_id FROM profile_records WHERE user_id = ? AND parent_id = '0' AND quantity > 0",
                        (uid,),
                    ).fetchall()
                    owned_iids = {str(r["item_id"]) for r in owned_u_rows}
                    owned_unit_keys = {uk for uk, ui in meta["units"].items() if str(ui["uid1"]) in owned_iids}
                    new_recs: list[tuple] = []
                    crid = self._provision_commander_in_list(new_recs, uid, state, meta, commander_key, owned_unit_keys)
                    if new_recs:
                        conn.executemany(
                            """
                            INSERT INTO profile_records (user_id, rec_id, item_id, parent_id, quantity, data_json, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            new_recs,
                        )
                else:
                    crid = str(cmd_row["rec_id"])

                if crid and tier is not None:
                    t_val = max(1, min(10, int(tier)))
                    # Set tier records `1..t_val` = 1, `> t_val` = 0
                    for t_str, t_uid in cinfo.get("tier_uids", {}).items():
                        tn = int(t_str)
                        _upsert_rec(str(t_uid), crid, 1 if tn <= t_val else 0)
                    # Unlock base abilities for `<= t_val`
                    for t_str, ab_uids in cinfo.get("base_abilities_by_tier", {}).items():
                        if int(t_str) <= t_val:
                            for au in ab_uids:
                                _upsert_rec(str(au), crid, 1)
                    # If caller didn't specify explicit talent_points, ensure at least authentic cumulative TP
                    if talent_points is None and tp_uid != "0":
                        cum_tp = sum(int(cinfo.get("tp_by_tier", {}).get(str(i), 0)) for i in range(2, t_val + 1))
                        cur_tp_row = conn.execute(
                            "SELECT quantity FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = '0' LIMIT 1",
                            (uid, tp_uid),
                        ).fetchone()
                        cur_tp = int(cur_tp_row["quantity"]) if cur_tp_row else 0
                        if cum_tp > cur_tp:
                            _upsert_rec(tp_uid, "0", cum_tp)

                if crid and talent_points is not None and tp_uid != "0":
                    _upsert_rec(tp_uid, "0", max(0, int(talent_points)))

                if crid and commander_xp is not None:
                    _upsert_rec(currencies["commander_xp_cents"], crid, max(0, int(commander_xp)) * 100)

            conn.execute(
                "UPDATE profiles SET next_rec_id = ?, saved = MAX(saved + 1, ?) WHERE user_id = ?",
                (state["next_id"], now_ms, uid),
            )
        return self.get_player_detail_admin(uid)

    def admin_modify_unit(
        self,
        user_id: int,
        unit_key: str = "",
        action: str = "grant",
        unit_xp: int | None = None,
        faction: str = "",
    ) -> dict[str, Any]:
        uid = int(user_id)
        meta = get_catalog_meta()
        currencies = meta["currencies"]
        now = int(time.time())
        now_ms = int(time.time() * 1000)

        target_keys: list[str] = []
        if action == "grant_all":
            target_keys = list(meta["units"].keys())
        elif action == "grant_faction" and faction:
            target_keys = [uk for uk, ui in meta["units"].items() if ui.get("faction") == faction]
        else:
            if unit_key not in meta["units"]:
                raise ValueError(f"Отряд не найден: {unit_key}")
            target_keys = [unit_key]

        with _DB_LOCK, self._connect() as conn:
            prof = conn.execute("SELECT next_rec_id FROM profiles WHERE user_id = ?", (uid,)).fetchone()
            if not prof:
                raise ValueError(f"Профиль игрока {uid} не найден.")
            state = {"next_id": int(prof["next_rec_id"]), "now": now}
            existing_root = {
                str(r["item_id"]): str(r["rec_id"])
                for r in conn.execute(
                    "SELECT rec_id, item_id FROM profile_records WHERE user_id = ? AND parent_id = '0' AND quantity > 0",
                    (uid,),
                ).fetchall()
            }
            state["root_items_seen"] = set(existing_root.keys())

            if action == "revoke":
                uinfo = meta["units"][target_keys[0]]
                uid1 = str(uinfo["uid1"])
                if uid1 in existing_root:
                    rid = existing_root[uid1]
                    conn.execute(
                        "UPDATE profile_records SET quantity = 0, updated_at = ? WHERE user_id = ? AND (rec_id = ? OR parent_id = ?)",
                        (now, uid, rid, rid),
                    )
            else:
                new_recs: list[tuple] = []
                for uk in target_keys:
                    uinfo = meta["units"][uk]
                    uid1 = str(uinfo["uid1"])
                    if uid1 not in existing_root:
                        init_xp = max(0, int(unit_xp)) * 100 if unit_xp is not None else 50000
                        rid = self._provision_unit_owned_in_list(new_recs, uid, state, meta, uk, initial_uxp=init_xp)
                        if rid:
                            existing_root[uid1] = rid
                    elif unit_xp is not None:
                        rid = existing_root[uid1]
                        uxp_row = conn.execute(
                            "SELECT rec_id FROM profile_records WHERE user_id = ? AND item_id = ? AND parent_id = ? LIMIT 1",
                            (uid, currencies["unit_xp_cents"], rid),
                        ).fetchone()
                        if uxp_row:
                            conn.execute(
                                "UPDATE profile_records SET quantity = ?, updated_at = ? WHERE user_id = ? AND rec_id = ?",
                                (max(0, int(unit_xp)) * 100, now, uid, uxp_row["rec_id"]),
                            )
                        else:
                            xrid = self._alloc_id(state)
                            conn.execute(
                                """
                                INSERT INTO profile_records (user_id, rec_id, item_id, parent_id, quantity, data_json, created_at, updated_at)
                                VALUES (?, ?, ?, ?, ?, '', ?, ?)
                                """,
                                (uid, xrid, currencies["unit_xp_cents"], rid, max(0, int(unit_xp)) * 100, now, now),
                            )
                if new_recs:
                    conn.executemany(
                        """
                        INSERT INTO profile_records (user_id, rec_id, item_id, parent_id, quantity, data_json, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        new_recs,
                    )

            conn.execute(
                "UPDATE profiles SET next_rec_id = ?, saved = MAX(saved + 1, ?) WHERE user_id = ?",
                (state["next_id"], now_ms, uid),
            )
        return self.get_player_detail_admin(uid)

    def admin_heal_or_reset_profile(self, user_id: int, reset: bool = False) -> dict[str, Any]:
        uid = int(user_id)
        with _DB_LOCK, self._connect() as conn:
            acc = conn.execute("SELECT display_name FROM accounts WHERE user_id = ?", (uid,)).fetchone()
            if not acc:
                raise ValueError(f"Аккаунт {uid} не найден.")
            if reset:
                self._provision_starter_profile(conn, uid, acc["display_name"])
            else:
                self._heal_profile_if_needed(conn, uid, acc["display_name"])
        return self.get_player_detail_admin(uid)

    def list_server_news(self) -> list[dict[str, Any]]:
        with _DB_LOCK, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM server_news ORDER BY pinned DESC, created_at DESC, id DESC LIMIT 50"
            ).fetchall()
            return [dict(r) for r in rows]

    def create_server_news(self, title: str, content: str, url: str = "", pinned: bool = False) -> dict[str, Any]:
        t = str(title or "").strip()
        c = str(content or "").strip()
        if not t or not c:
            raise ValueError("Заголовок и текст новости обязательны.")
        now = int(time.time())
        with _DB_LOCK, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO server_news (title, content, url, pinned, created_at) VALUES (?, ?, ?, ?, ?)",
                (t, c, str(url or "").strip(), 1 if pinned else 0, now),
            )
            row = conn.execute("SELECT * FROM server_news WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def delete_server_news(self, news_id: int) -> bool:
        with _DB_LOCK, self._connect() as conn:
            cur = conn.execute("DELETE FROM server_news WHERE id = ?", (int(news_id),))
            return cur.rowcount > 0

    def get_donations_log(self, limit: int = 100) -> list[dict[str, Any]]:
        with _DB_LOCK, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM donations ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_monetization_summary(self) -> dict[str, Any]:
        meta = get_catalog_meta()
        prem_id = str(meta["currencies"].get("premium_one_minute", ""))
        now_ms = int(time.time() * 1000)
        now_s = int(time.time())
        with _DB_LOCK, self._connect() as conn:
            total_players = int(conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()["c"])
            banned_players = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM accounts WHERE is_banned = 1 AND (ban_until = 0 OR ban_until > ?)",
                    (now_s,),
                ).fetchone()["c"]
            )
            total_battles = int(conn.execute("SELECT COALESCE(SUM(battles), 0) AS c FROM player_stats").fetchone()["c"])
            active_vips = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM profile_records WHERE parent_id = '0' AND item_id = ? AND quantity > ?",
                    (prem_id, now_ms),
                ).fetchone()["c"]
            )
            promos_count = int(conn.execute("SELECT COUNT(*) AS c FROM promo_codes").fetchone()["c"])
            promo_redemptions = int(conn.execute("SELECT COUNT(*) AS c FROM promo_redemptions").fetchone()["c"])
            don_count = int(
                conn.execute("SELECT COUNT(*) AS c FROM donations WHERE amount_money > 0").fetchone()["c"]
            )
            rev_rows = conn.execute(
                "SELECT currency, SUM(amount_money) AS total FROM donations WHERE amount_money > 0 GROUP BY currency"
            ).fetchall()
            revenue_by_currency = {r["currency"]: round(float(r["total"] or 0.0), 2) for r in rev_rows}
            return {
                "total_players": total_players,
                "banned_players": banned_players,
                "total_battles": total_battles,
                "active_vips": active_vips,
                "promos_count": promos_count,
                "promo_redemptions": promo_redemptions,
                "paid_donations_count": don_count,
                "revenue_by_currency": revenue_by_currency,
            }

    # ------------------------------------------------------------------
    # Disk-Backed Battle Results (`battle_results` table, 0 bytes in RAM!)
    # ------------------------------------------------------------------
    def save_battle_result(
        self,
        battle_key: str,
        user_id: int,
        doc: dict[str, Any],
        battle_id: str = "",
        created_at: int | None = None,
    ) -> None:
        ts = int(time.time()) if created_at is None else int(created_at)
        bkey = str(battle_key or "").strip() or f"battle_{ts}"
        bid = str(battle_id or doc.get("battle_id") or "")
        payload = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
        with _DB_LOCK, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO battle_results (battle_key, user_id, battle_id, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(battle_key, user_id) DO UPDATE SET
                    battle_id = excluded.battle_id,
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at
                """,
                (bkey, int(user_id), bid, payload, ts),
            )

    def get_battle_result(self, battle_key_or_id: str, user_id: int | None = None) -> dict[str, Any] | None:
        key = str(battle_key_or_id or "").strip()
        with _DB_LOCK, self._connect() as conn:
            row = None
            if key and user_id is not None:
                row = conn.execute(
                    "SELECT payload_json FROM battle_results WHERE (battle_key = ? OR battle_id = ?) AND user_id = ? ORDER BY created_at DESC LIMIT 1",
                    (key, key, int(user_id)),
                ).fetchone()
            if not row and key:
                row = conn.execute(
                    "SELECT payload_json FROM battle_results WHERE battle_key = ? OR battle_id = ? ORDER BY created_at DESC LIMIT 1",
                    (key, key),
                ).fetchone()
            if not row and user_id is not None:
                row = conn.execute(
                    "SELECT payload_json FROM battle_results WHERE user_id = ? ORDER BY created_at DESC LIMIT 1",
                    (int(user_id),),
                ).fetchone()
            if not row:
                return None
            try:
                return json.loads(row["payload_json"])
            except Exception:
                return None

    # ------------------------------------------------------------------
    # Storage Telemetry & Automated Retention Maintenance Cleanup
    # ------------------------------------------------------------------
    def get_storage_stats(self, log_path: str | None = None) -> dict[str, Any]:
        counts: dict[str, int] = {}
        with _DB_LOCK, self._connect() as conn:
            existing_tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            for tbl in ("accounts", "sessions", "battle_results", "replays", "admin_audit_log", "donations", "ip_bruteforce"):
                if tbl in existing_tables:
                    counts[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM [{tbl}]").fetchone()[0])
                else:
                    counts[tbl] = 0

        db_bytes = os.path.getsize(self.db_path) if os.path.exists(self.db_path) else 0
        s3_dir = os.path.join(os.path.dirname(self.db_path), "s3_storage")
        s3_bytes = 0
        s3_files = 0
        if os.path.isdir(s3_dir):
            for root, _dirs, files in os.walk(s3_dir):
                for fn in files:
                    try:
                        s3_bytes += os.path.getsize(os.path.join(root, fn))
                        s3_files += 1
                    except OSError:
                        pass

        log_bytes = 0
        log_files = 0
        if log_path:
            ldir = os.path.dirname(log_path)
            lbase = os.path.basename(log_path)
            if os.path.isdir(ldir):
                for fn in os.listdir(ldir):
                    if fn == lbase or fn.startswith(lbase + "."):
                        try:
                            log_bytes += os.path.getsize(os.path.join(ldir, fn))
                            log_files += 1
                        except OSError:
                            pass

        return {
            "db_bytes": db_bytes,
            "db_kb": round(db_bytes / 1024.0, 1),
            "s3_bytes": s3_bytes,
            "s3_kb": round(s3_bytes / 1024.0, 1),
            "s3_files": s3_files,
            "log_bytes": log_bytes,
            "log_kb": round(log_bytes / 1024.0, 1),
            "log_files": log_files,
            "counts": counts,
            "last_cleanup": getattr(self, "last_maintenance_report", None),
        }

    def run_maintenance_cleanup(
        self,
        maint_cfg: dict[str, Any] | None = None,
        *,
        vacuum: bool = False,
        now_ts: int | None = None,
    ) -> dict[str, Any]:
        cfg = maint_cfg if isinstance(maint_cfg, dict) else (load_server_config().get("maintenance") or {})
        now = int(time.time()) if now_ts is None else int(now_ts)

        br_days = max(0, int(cfg.get("battle_results_retention_days", 14) or 0))
        rep_days = max(0, int(cfg.get("replays_retention_days", 30) or 0))
        rep_max = max(0, int(cfg.get("replays_max_per_player", 50) or 0))
        ses_days = max(0, int(cfg.get("sessions_retention_days", 30) or 0))
        ses_max = max(0, int(cfg.get("sessions_max_per_player", 5) or 0))
        aud_days = max(0, int(cfg.get("audit_log_retention_days", 90) or 0))

        deleted = {
            "battle_results": 0,
            "replays": 0,
            "sessions": 0,
            "admin_audit_log": 0,
            "ip_bruteforce": 0,
        }

        with _DB_LOCK, self._connect() as conn:
            existing_tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }

            # 1. Battle results older than N days
            if br_days > 0 and "battle_results" in existing_tables:
                cutoff = now - br_days * 86400
                cur = conn.execute("DELETE FROM battle_results WHERE created_at > 0 AND created_at < ?", (cutoff,))
                deleted["battle_results"] += int(cur.rowcount or 0)

            # 2. Replays older than N days (never delete player-pinned favourites!)
            if rep_days > 0 and "replays" in existing_tables:
                cutoff = now - rep_days * 86400
                cur = conn.execute(
                    "DELETE FROM replays WHERE is_favourite = 0 AND created_at > 0 AND created_at < ?",
                    (cutoff,),
                )
                deleted["replays"] += int(cur.rowcount or 0)

            # 2b. Cap non-favourite replays per player
            if rep_max > 0 and "replays" in existing_tables:
                uids = [r[0] for r in conn.execute("SELECT DISTINCT user_id FROM replays WHERE is_favourite = 0").fetchall()]
                for uid in uids:
                    cur = conn.execute(
                        """
                        DELETE FROM replays
                        WHERE user_id = ? AND is_favourite = 0 AND battle_id NOT IN (
                            SELECT battle_id FROM replays
                            WHERE user_id = ? AND is_favourite = 0
                            ORDER BY created_at DESC LIMIT ?
                        )
                        """,
                        (uid, uid, rep_max),
                    )
                    deleted["replays"] += int(cur.rowcount or 0)

            # 3. Stale or expired sessions
            if ses_days > 0 and "sessions" in existing_tables:
                cutoff = now - ses_days * 86400
                cur = conn.execute(
                    "DELETE FROM sessions WHERE (created_at > 0 AND created_at < ?) OR (expires_at > 0 AND expires_at < ?)",
                    (cutoff, now),
                )
                deleted["sessions"] += int(cur.rowcount or 0)

            # 3b. Keep at most N freshest sessions per player
            if ses_max > 0 and "sessions" in existing_tables:
                uids = [r[0] for r in conn.execute("SELECT DISTINCT user_id FROM sessions").fetchall()]
                for uid in uids:
                    cur = conn.execute(
                        """
                        DELETE FROM sessions
                        WHERE user_id = ? AND token NOT IN (
                            SELECT token FROM sessions
                            WHERE user_id = ?
                            ORDER BY created_at DESC, rowid DESC LIMIT ?
                        )
                        """,
                        (uid, uid, ses_max),
                    )
                    deleted["sessions"] += int(cur.rowcount or 0)

            # 4. Old admin audit entries
            if aud_days > 0 and "admin_audit_log" in existing_tables:
                cutoff = now - aud_days * 86400
                cur = conn.execute("DELETE FROM admin_audit_log WHERE created_at > 0 AND created_at < ?", (cutoff,))
                deleted["admin_audit_log"] += int(cur.rowcount or 0)

            # 5. Expired IP anti-bruteforce records (expired for > 24h)
            if "ip_bruteforce" in existing_tables:
                cur = conn.execute(
                    "DELETE FROM ip_bruteforce WHERE blocked_until <= ? AND updated_at < ?",
                    (float(now), float(now - 86400)),
                )
                deleted["ip_bruteforce"] += int(cur.rowcount or 0)

        vacuumed = False
        if vacuum:
            try:
                with _DB_LOCK:
                    vconn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
                    try:
                        vconn.execute("VACUUM")
                        vacuumed = True
                    finally:
                        vconn.close()
            except Exception:
                vacuumed = False

        report = {
            "ran_at": now,
            "deleted": deleted,
            "total_deleted": sum(deleted.values()),
            "vacuumed": vacuumed,
        }
        self.last_maintenance_report = report
        return report


db = ArenaDatabase()

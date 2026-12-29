import ctypes
import functools
import gc
import json
import os
import socket
import sqlite3
import sys
from typing import Any

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SERVER_DIR)
DATA_DIR = os.path.join(SERVER_DIR, "data")
DB_PATH = os.environ.get("TWA_DB_PATH") or os.path.join(DATA_DIR, "arena.db")
SERVER_CONFIG_PATH = os.environ.get("TWA_CONFIG_PATH") or os.path.join(SERVER_DIR, "server_config.json")
CATALOG_META_PATH = os.path.join(DATA_DIR, "server_catalog_meta.json")
CATALOG_INDEX_PATH = os.path.join(DATA_DIR, ".catalog_index.sqlite")

DEFAULT_CONFIG = {
    "server_name": "Total War: Arena — Open Dedicated Server",
    "motd": "Welcome Commanders! PvP, Co-op vs AI, Private Lobbies, Shop/VIP & Community Mods enabled.",
    "region": "global",
    "bind_host": "0.0.0.0",
    "public_host": "auto",
    "http_port": 8000,
    "xmpp_port": 5222,
    "ping_udp_port": 55563,
    "relay_tcp_port": 55564,
    "voice_udp_port": 55565,
    "tick_interval_ms": 100,
    "pvp_team_size": 10,
    "pvp_min_humans_timeout_sec": 12,
    "pve_team_size": 10,
    "starter_economy": {
        "silver_cents": 25000000,
        "gold_cents": 2500000,
        "free_xp_cents": 5000000,
        "vip_days": 7,
    },
    "vip_reward_multiplier": 1.5,
    "battle_rewards": {
        "win_silver_cents": 150000,
        "loss_silver_cents": 85000,
        "win_unit_xp_cents": 45000,
        "loss_unit_xp_cents": 25000,
        "win_commander_xp_cents": 35000,
        "loss_commander_xp_cents": 20000,
        "win_free_xp_cents": 12000,
        "loss_free_xp_cents": 6000,
    },
    "mods_enabled": True,
    "mods_dir": "mods",
    "client_lua_enabled": False,
    "server_password": "",
    "beacon_enabled": True,
    "beacon_marker": "twamp-server-beacon-v1",
    "lan_beacon_port": 55566,
    "maintenance": {
        "auto_cleanup_enabled": True,
        "cleanup_interval_minutes": 60,
        "log_max_mb": 10,
        "log_backup_count": 3,
        "battle_results_retention_days": 14,
        "replays_retention_days": 30,
        "replays_max_per_player": 50,
        "sessions_retention_days": 30,
        "sessions_max_per_player": 5,
        "audit_log_retention_days": 90,
    },
    "updates": {
        "repo": "ceyada/twamp",
        "auto_check_enabled": True,
        "auto_install_enabled": False,
        "check_interval_minutes": 60,
        "wait_for_empty_battles": True,
    },
    "monetization": {
        "admin_panel_enabled": True,
        "admin_api_key": "CHANGE_ME_ADMIN_SECRET_KEY",
        "webhook_secret": "CHANGE_ME_WEBHOOK_HMAC_SECRET",
        "freekassa_merchant_id": "",
        "freekassa_secret2": "",
        "external_checkout_url": "",
        "store_currency": "RUB",
    },
}


def load_server_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg["monetization"] = dict(DEFAULT_CONFIG["monetization"])
    cfg["maintenance"] = dict(DEFAULT_CONFIG["maintenance"])
    cfg["updates"] = dict(DEFAULT_CONFIG["updates"])
    cfg_path = SERVER_CONFIG_PATH
    if not os.path.exists(cfg_path):
        example_path = os.path.join(SERVER_DIR, "server_config.example.json")
        if os.path.exists(example_path):
            try:
                import shutil
                os.makedirs(os.path.dirname(os.path.abspath(cfg_path)), exist_ok=True)
                shutil.copyfile(example_path, cfg_path)
            except Exception:
                cfg_path = example_path
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                user_cfg = json.load(f)
            mon_user = user_cfg.get("monetization")
            maint_user = user_cfg.get("maintenance")
            upd_user = user_cfg.get("updates")
            cfg.update(user_cfg)
            if isinstance(mon_user, dict):
                merged_mon = dict(DEFAULT_CONFIG["monetization"])
                merged_mon.update(mon_user)
                cfg["monetization"] = merged_mon
            if isinstance(maint_user, dict):
                merged_maint = dict(DEFAULT_CONFIG["maintenance"])
                merged_maint.update(maint_user)
                cfg["maintenance"] = merged_maint
            if isinstance(upd_user, dict):
                merged_upd = dict(DEFAULT_CONFIG["updates"])
                merged_upd.update(upd_user)
                cfg["updates"] = merged_upd
        except Exception:
            pass

    # Optional environment variable overrides for Docker / systemd / Cloud VPS
    env_str = {
        "TWA_SERVER_NAME": "server_name",
        "TWA_MOTD": "motd",
        "TWA_REGION": "region",
        "TWA_BIND_HOST": "bind_host",
        "TWA_PUBLIC_HOST": "public_host",
        "TWA_SERVER_PASSWORD": "server_password",
        "TWA_BEACON_MARKER": "beacon_marker",
    }
    for ek, ck in env_str.items():
        if ek in os.environ and os.environ.get(ek) is not None and (ek == "TWA_SERVER_PASSWORD" or os.environ.get(ek)):
            cfg[ck] = os.environ[ek]

    if os.environ.get("TWA_BEACON_ENABLED", "").strip().lower() in ("0", "false", "no", "off"):
        cfg["beacon_enabled"] = False
    elif os.environ.get("TWA_BEACON_ENABLED", "").strip().lower() in ("1", "true", "yes", "on"):
        cfg["beacon_enabled"] = True

    env_int = {
        "TWA_HTTP_PORT": "http_port",
        "TWA_XMPP_PORT": "xmpp_port",
        "TWA_UDP_PORT": "ping_udp_port",
        "TWA_RELAY_PORT": "relay_tcp_port",
        "TWA_VOICE_PORT": "voice_udp_port",
        "TWA_LAN_BEACON_PORT": "lan_beacon_port",
    }
    for ek, ck in env_int.items():
        if os.environ.get(ek, "").isdigit():
            cfg[ck] = int(os.environ[ek])

    mon_env = {
        "TWA_ADMIN_KEY": "admin_api_key",
        "TWA_WEBHOOK_SECRET": "webhook_secret",
        "TWA_FREEKASSA_MERCHANT_ID": "freekassa_merchant_id",
        "TWA_FREEKASSA_SECRET2": "freekassa_secret2",
        "TWA_CHECKOUT_URL": "external_checkout_url",
        "TWA_STORE_CURRENCY": "store_currency",
    }
    for ek, mk in mon_env.items():
        if os.environ.get(ek):
            cfg["monetization"][mk] = os.environ[ek]

    return cfg


def detect_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def resolve_public_host(request_host_header: str | None = None) -> tuple[str, int]:
    """
    Returns `(ip_or_host, http_port)` dynamically so clients connecting via
    `127.0.0.1`, LAN IP (`192.168.x.x`), Radmin VPN (`26.x.x.x`), Hamachi (`25.x.x.x`),
    or public VPS IP/domain automatically get matching HTTP/XMPP/UDP/Relay endpoints!
    """
    cfg = load_server_config()
    default_port = int(cfg.get("http_port", 8000))
    pub = str(cfg.get("public_host", "auto")).strip()
    if pub and pub.lower() != "auto":
        if ":" in pub:
            h, p = pub.rsplit(":", 1)
            return h, int(p)
        return pub, default_port

    if request_host_header:
        hdr = request_host_header.strip()
        if ":" in hdr:
            h, p = hdr.rsplit(":", 1)
            try:
                return h, int(p)
            except ValueError:
                return h, default_port
        if hdr and not hdr.endswith(".local") and not hdr.endswith(".com"):
            return hdr, default_port

    return "127.0.0.1", default_port


def trim_memory() -> None:
    """Runs Python GC and returns freed glibc arenas to Linux OS via malloc_trim(0)."""
    gc.collect()
    if sys.platform.startswith("linux"):
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass


class _SqlitePoActionsMap:
    """
    Memory-efficient dict-compatible view over the 78,183 `po_actions` entries stored in
    `.catalog_index.sqlite`. Cuts steady-state server RAM by ~55 MB compared to keeping
    all 78k parsed dicts in Python memory, while preserving O(1) `<0.1ms` lookup speed.
    """

    def __init__(self, db_path: str):
        self._db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA query_only = ON")
        self._count: int | None = None
        self._fetch_raw = functools.lru_cache(maxsize=512)(self._fetch_raw_uncached)

    def _fetch_raw_uncached(self, key: str) -> str | None:
        row = self._conn.execute(
            "SELECT payload FROM po_actions WHERE po_id = ?", (key,)
        ).fetchone()
        return row[0] if row else None

    def get(self, key: str, default: Any = None) -> Any:
        raw = self._fetch_raw(str(key))
        if raw is None:
            return default
        return json.loads(raw)

    def __getitem__(self, key: str) -> Any:
        val = self.get(key)
        if val is None:
            raise KeyError(key)
        return val

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        return self._fetch_raw(key) is not None

    def __len__(self) -> int:
        if self._count is None:
            row = self._conn.execute("SELECT COUNT(*) FROM po_actions").fetchone()
            self._count = int(row[0]) if row else 0
        return self._count

    def __bool__(self) -> bool:
        return len(self) > 0

    def keys(self):
        for (k,) in self._conn.execute("SELECT po_id FROM po_actions"):
            yield k

    def items(self):
        for k, raw in self._conn.execute("SELECT po_id, payload FROM po_actions"):
            yield k, json.loads(raw)

    def iter_all_dict(self) -> dict[str, Any]:
        """Bulk streaming iterator (used only when economy overlay rebuilds)."""
        return {k: json.loads(raw) for k, raw in self._conn.execute("SELECT po_id, payload FROM po_actions")}

    def close(self) -> None:
        try:
            self._fetch_raw.cache_clear()
            self._conn.close()
        except Exception:
            pass


_CATALOG_CACHE: dict | None = None
_CATALOG_SOURCE_SIG: str | None = None


def _ensure_catalog_index(source_sig: str) -> None:
    """Builds `.catalog_index.sqlite` once whenever `server_catalog_meta.json` changes."""
    if os.path.exists(CATALOG_INDEX_PATH):
        try:
            chk = sqlite3.connect(CATALOG_INDEX_PATH)
            row = chk.execute("SELECT v FROM meta_kv WHERE k = 'source_sig'").fetchone()
            chk.close()
            if row and row[0] == source_sig:
                return
        except Exception:
            pass

    tmp_path = f"{CATALOG_INDEX_PATH}.tmp.{os.getpid()}"
    if os.path.exists(tmp_path):
        os.remove(tmp_path)

    with open(CATALOG_META_PATH, "r", encoding="utf-8") as f:
        full_meta = json.load(f)

    po_actions = full_meta.pop("po_actions", {}) or {}
    core_json = json.dumps(full_meta, separators=(",", ":"), ensure_ascii=False)
    del full_meta

    conn = sqlite3.connect(tmp_path)
    try:
        conn.execute("PRAGMA journal_mode = OFF")
        conn.execute("PRAGMA synchronous = OFF")
        conn.execute("CREATE TABLE meta_kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        conn.execute("CREATE TABLE po_actions (po_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        conn.execute("INSERT INTO meta_kv(k, v) VALUES ('source_sig', ?)", (source_sig,))
        conn.execute("INSERT INTO meta_kv(k, v) VALUES ('core_json', ?)", (core_json,))
        conn.executemany(
            "INSERT INTO po_actions(po_id, payload) VALUES (?, ?)",
            (
                (str(k), json.dumps(v, separators=(",", ":"), ensure_ascii=False))
                for k, v in po_actions.items()
            ),
        )
        conn.commit()
    finally:
        conn.close()
        del po_actions
        del core_json

    os.replace(tmp_path, CATALOG_INDEX_PATH)
    trim_memory()


def get_catalog_meta() -> dict:
    global _CATALOG_CACHE, _CATALOG_SOURCE_SIG
    if not os.path.exists(CATALOG_META_PATH):
        raise FileNotFoundError(
            f"Missing pre-generated game data file: {CATALOG_META_PATH}. "
            "Restore server/data/*.json from the release archive."
        )
    st = os.stat(CATALOG_META_PATH)
    source_sig = f"{st.st_mtime_ns}:{st.st_size}"
    if _CATALOG_CACHE is not None and _CATALOG_SOURCE_SIG == source_sig:
        return _CATALOG_CACHE

    if _CATALOG_CACHE is not None:
        old_po = _CATALOG_CACHE.get("po_actions")
        if hasattr(old_po, "close"):
            old_po.close()
        _CATALOG_CACHE = None

    _ensure_catalog_index(source_sig)
    conn = sqlite3.connect(CATALOG_INDEX_PATH)
    try:
        row = conn.execute("SELECT v FROM meta_kv WHERE k = 'core_json'").fetchone()
        core = json.loads(row[0]) if row else {}
    finally:
        conn.close()
    core["po_actions"] = _SqlitePoActionsMap(CATALOG_INDEX_PATH)
    _CATALOG_CACHE = core
    _CATALOG_SOURCE_SIG = source_sig
    return _CATALOG_CACHE

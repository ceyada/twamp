import json
import os
import socket

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SERVER_DIR)
DATA_DIR = os.path.join(SERVER_DIR, "data")
DB_PATH = os.environ.get("TWA_DB_PATH") or os.path.join(DATA_DIR, "arena.db")
SERVER_CONFIG_PATH = os.environ.get("TWA_CONFIG_PATH") or os.path.join(SERVER_DIR, "server_config.json")
CATALOG_META_PATH = os.path.join(DATA_DIR, "server_catalog_meta.json")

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
            cfg.update(user_cfg)
            if isinstance(mon_user, dict):
                merged_mon = dict(DEFAULT_CONFIG["monetization"])
                merged_mon.update(mon_user)
                cfg["monetization"] = merged_mon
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


_CATALOG_CACHE: dict | None = None


def get_catalog_meta() -> dict:
    global _CATALOG_CACHE
    if _CATALOG_CACHE is None:
        if not os.path.exists(CATALOG_META_PATH):
            raise FileNotFoundError(
                f"Missing pre-generated game data file: {CATALOG_META_PATH}. "
                "Restore server/data/*.json from the release archive."
            )
        with open(CATALOG_META_PATH, "r", encoding="utf-8") as f:
            _CATALOG_CACHE = json.load(f)
    return _CATALOG_CACHE

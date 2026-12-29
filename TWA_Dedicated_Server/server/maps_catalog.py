"""
Unified Battlefields & Game Modes Catalog (`server/maps_catalog.py`)

All 16 physically verified battlefields from `data/terrain_maps_0..16.pack` + `wad.pack/db/battles_tables`,
each playable in BOTH:
  - `territory`    (`<base>_territory`) — Territory / Respawn & Capture Points
  - `annihilation` (`<base>`)           — Classic / 1 Life & Base Capture (works with AI bots too via runtime guard!)

Includes 4 previously hidden/locked maps (`oasis`, `changban`, `vesuvius`, `mycale`) whose full
24-file terrain packs, `bmd_data` escalation XMLs, respawn/capture zones, minimaps, and RU/EN
localizations are physically present in the client!
"""

from __future__ import annotations

from typing import Any

from server.config import load_server_config

# Ordered iconic-first so Rubicon & the 4 unlocked hidden maps are easy to find!
VERIFIED_BATTLEFIELDS: list[dict[str, Any]] = [
    {"key": "rubicon", "name_ru": "Рубикон", "name_en": "Rubicon", "hidden_unlock": False},
    {"key": "oasis", "name_ru": "Оазис", "name_en": "Oasis", "hidden_unlock": True},
    {"key": "changban", "name_ru": "Чанбань", "name_en": "Changban", "hidden_unlock": True},
    {"key": "vesuvius", "name_ru": "Везувий", "name_en": "Vesuvius", "hidden_unlock": True},
    {"key": "mycale", "name_ru": "Микале", "name_en": "Mycale", "hidden_unlock": True},
    {"key": "salernum", "name_ru": "Салернум", "name_en": "Salernum", "hidden_unlock": False},
    {"key": "alps", "name_ru": "Альпы", "name_en": "Alps", "hidden_unlock": False},
    {"key": "thermopylae", "name_ru": "Фермопилы", "name_en": "Thermopylae", "hidden_unlock": False},
    {"key": "marathon", "name_ru": "Марафон", "name_en": "Marathon", "hidden_unlock": False},
    {"key": "teutoburg_forest", "name_ru": "Тевтобургский лес", "name_en": "Teutoburg Forest", "hidden_unlock": False},
    {"key": "capitoline_hill", "name_ru": "Капитолийский холм", "name_en": "Capitoline Hill", "hidden_unlock": False},
    {"key": "capua", "name_ru": "Капуя", "name_en": "Capua", "hidden_unlock": False},
    {"key": "gergovia", "name_ru": "Герговия", "name_en": "Gergovia", "hidden_unlock": False},
    {"key": "germania", "name_ru": "Германия", "name_en": "Germania", "hidden_unlock": False},
    {"key": "hadrians_wall", "name_ru": "Вал Адриана", "name_en": "Hadrian's Wall", "hidden_unlock": False},
    {"key": "passage_of_augustus", "name_ru": "Перевал Августа", "name_en": "Passage of Augustus", "hidden_unlock": False},
]

BATTLEFIELD_BY_KEY: dict[str, dict[str, Any]] = {m["key"]: m for m in VERIFIED_BATTLEFIELDS}
ALL_BASE_KEYS: list[str] = [m["key"] for m in VERIFIED_BATTLEFIELDS]
ALL_TERRITORY_MAP_KEYS: list[str] = [f"{k}_territory" for k in ALL_BASE_KEYS]
ALL_CLASSIC_MAP_KEYS: list[str] = list(ALL_BASE_KEYS)
ALL_PLAYABLE_MAP_KEYS: list[str] = ALL_TERRITORY_MAP_KEYS + ALL_CLASSIC_MAP_KEYS


def get_disabled_maps() -> set[str]:
    cfg = load_server_config()
    mp = cfg.get("maps_pool") or {}
    return {str(x).strip().lower() for x in (mp.get("disabled_maps") or []) if x}


def get_enabled_maps_by_mode() -> tuple[list[str], list[str]]:
    """Returns `(enabled_territory_keys, enabled_classic_keys)` respecting Admin v2 `maps_pool`."""
    disabled = get_disabled_maps()
    terr = [m for m in ALL_TERRITORY_MAP_KEYS if m not in disabled]
    clas = [m for m in ALL_CLASSIC_MAP_KEYS if m not in disabled]
    return (terr or list(ALL_TERRITORY_MAP_KEYS)), (clas or list(ALL_CLASSIC_MAP_KEYS))


def get_enabled_playable_maps() -> list[str]:
    """Ordered list of all enabled map variants (Territory first, then Classic) for Custom Battles & `maps.json`."""
    cfg = load_server_config()
    mp = cfg.get("maps_pool") or {}
    disabled = get_disabled_maps()
    default_map = str(mp.get("default_map") or "rubicon_territory").strip().lower()
    enabled = [m for m in ALL_PLAYABLE_MAP_KEYS if m not in disabled]
    if not enabled:
        enabled = list(ALL_PLAYABLE_MAP_KEYS)
    if default_map in enabled:
        enabled.remove(default_map)
        enabled.insert(0, default_map)
    return enabled


def normalize_preferred_map(raw: Any) -> str:
    """
    Normalizes any user-supplied map selector (English/Russian name, base key, or `*_territory` key)
    into either `"random"` or one of the 16 canonical base keys (e.g. `"oasis"`, `"changban"`).
    """
    s = str(raw or "").strip().lower()
    if not s or s in ("random", "any", "all", "auto", "случайная", "случайно", "любая", "рандом", "0"):
        return "random"
    base = s[:-10] if s.endswith("_territory") else s
    if base in BATTLEFIELD_BY_KEY:
        return base
    # Match by exact or partial Russian / English display name or slug prefix
    s_clean = s.replace("-", " ").replace("_", " ")
    for m in VERIFIED_BATTLEFIELDS:
        k_clean = m["key"].replace("_", " ")
        ru = m["name_ru"].lower()
        en = m["name_en"].lower()
        if s_clean in (k_clean, ru, en):
            return m["key"]
    for m in VERIFIED_BATTLEFIELDS:
        k_clean = m["key"].replace("_", " ")
        ru = m["name_ru"].lower()
        en = m["name_en"].lower()
        if ru.startswith(s_clean) or en.startswith(s_clean) or k_clean.startswith(s_clean) or s_clean in ru or s_clean in en:
            return m["key"]
    return "random"


def map_display_name(map_key: str, lang: str = "ru") -> str:
    s = str(map_key or "").strip().lower()
    if not s or s == "random":
        return "Случайная" if lang == "ru" else "Random"
    is_terr = s.endswith("_territory")
    base = s[:-10] if is_terr else s
    info = BATTLEFIELD_BY_KEY.get(base)
    if not info:
        return map_key
    return info["name_ru"] if lang == "ru" else info["name_en"]


def get_public_maps_payload() -> list[dict[str, Any]]:
    """Structured map list exposed by `/api/server/info` for TWA Launcher & tools."""
    disabled = get_disabled_maps()
    out: list[dict[str, Any]] = []
    for m in VERIFIED_BATTLEFIELDS:
        k = m["key"]
        t_ok = f"{k}_territory" not in disabled
        c_ok = k not in disabled
        if not (t_ok or c_ok):
            continue
        modes = []
        if t_ok:
            modes.append("territory")
        if c_ok:
            modes.append("annihilation")
        out.append(
            {
                "key": k,
                "name_ru": m["name_ru"],
                "name_en": m["name_en"],
                "hidden_unlock": bool(m["hidden_unlock"]),
                "modes": modes,
            }
        )
    return out

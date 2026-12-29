"""
Unified Battlefields, Bitmask Encoding & Game Modes Catalog (`server/maps_catalog.py`)

All 16 physically verified battlefields from `data/terrain_maps_0..16.pack` + `wad.pack/db/battles_tables`,
each playable in BOTH:
  - `territory`    (`<base>_territory`) — Territory / Respawn & Capture Points
  - `annihilation` (`<base>`)           — Classic / 1 Life & Base Capture (works with AI bots via runtime guard!)

Includes 4 unlocked hidden maps (`oasis`, `changban`, `vesuvius`, `mycale`) whose full
24-file terrain packs, `bmd_data` escalation XMLs, respawn/capture zones, minimaps, and RU/EN
localizations are physically present in the client and live-verified in combat!
"""

from __future__ import annotations

from typing import Any

from server.config import load_server_config

# Canonical bit order (bit 0..15) — NEVER reorder existing entries so saved masks stay 100% stable!
VERIFIED_BATTLEFIELDS: list[dict[str, Any]] = [
    {"key": "rubicon", "name_ru": "Рубикон", "name_en": "Rubicon", "name_es": "Rubicón", "hidden_unlock": False},
    {"key": "oasis", "name_ru": "Оазис", "name_en": "Oasis", "name_es": "Oasis", "hidden_unlock": True},
    {"key": "changban", "name_ru": "Чанбань", "name_en": "Changban", "name_es": "Changban", "hidden_unlock": True},
    {"key": "vesuvius", "name_ru": "Везувий", "name_en": "Vesuvius", "name_es": "Vesubio", "hidden_unlock": True},
    {"key": "mycale", "name_ru": "Микале", "name_en": "Mycale", "name_es": "Mícala", "hidden_unlock": True},
    {"key": "salernum", "name_ru": "Салернум", "name_en": "Salernum", "name_es": "Salerno", "hidden_unlock": False},
    {"key": "alps", "name_ru": "Альпы", "name_en": "Alps", "name_es": "Alpes", "hidden_unlock": False},
    {"key": "thermopylae", "name_ru": "Фермопилы", "name_en": "Thermopylae", "name_es": "Termópilas", "hidden_unlock": False},
    {"key": "marathon", "name_ru": "Марафон", "name_en": "Marathon", "name_es": "Maratón", "hidden_unlock": False},
    {"key": "teutoburg_forest", "name_ru": "Тевтобургский лес", "name_en": "Teutoburg Forest", "name_es": "Bosque de Teutoburgo", "hidden_unlock": False},
    {"key": "capitoline_hill", "name_ru": "Капитолийский холм", "name_en": "Capitoline Hill", "name_es": "Colina Capitolina", "hidden_unlock": False},
    {"key": "capua", "name_ru": "Капуя", "name_en": "Capua", "name_es": "Capua", "hidden_unlock": False},
    {"key": "gergovia", "name_ru": "Герговия", "name_en": "Gergovia", "name_es": "Gergovia", "hidden_unlock": False},
    {"key": "germania", "name_ru": "Германия", "name_en": "Germania", "name_es": "Germania", "hidden_unlock": False},
    {"key": "hadrians_wall", "name_ru": "Вал Адриана", "name_en": "Hadrian's Wall", "name_es": "Muro de Adriano", "hidden_unlock": False},
    {"key": "passage_of_augustus", "name_ru": "Перевал Августа", "name_en": "Passage of Augustus", "name_es": "Paso de Augusto", "hidden_unlock": False},
]

BATTLEFIELD_BY_KEY: dict[str, dict[str, Any]] = {m["key"]: m for m in VERIFIED_BATTLEFIELDS}
BATTLEFIELD_BIT_INDEX: dict[str, int] = {m["key"]: idx for idx, m in enumerate(VERIFIED_BATTLEFIELDS)}
ALL_BASE_KEYS: list[str] = [m["key"] for m in VERIFIED_BATTLEFIELDS]
ALL_MAPS_MASK: int = (1 << len(VERIFIED_BATTLEFIELDS)) - 1
ALL_TERRITORY_MAP_KEYS: list[str] = [f"{k}_territory" for k in ALL_BASE_KEYS]
ALL_CLASSIC_MAP_KEYS: list[str] = list(ALL_BASE_KEYS)
ALL_PLAYABLE_MAP_KEYS: list[str] = ALL_TERRITORY_MAP_KEYS + ALL_CLASSIC_MAP_KEYS


def get_disabled_maps() -> set[str]:
    cfg = load_server_config()
    mp = cfg.get("maps_pool") or {}
    return {str(x).strip().lower() for x in (mp.get("disabled_maps") or []) if x}


def get_allowed_battle_modes() -> list[str]:
    cfg = load_server_config()
    mp = cfg.get("maps_pool") or {}
    raw = mp.get("allowed_modes")
    if isinstance(raw, list):
        valid = [str(m).strip().lower() for m in raw if str(m).strip().lower() in ("territory", "annihilation")]
        if valid:
            return list(dict.fromkeys(valid))
    if not bool(cfg.get("classic_mode_with_ai", True)):
        return ["territory", "annihilation"]
    return ["territory", "annihilation"]


def get_enabled_maps_by_mode() -> tuple[list[str], list[str]]:
    """Returns `(enabled_territory_keys, enabled_classic_keys)` respecting Admin v2 `maps_pool`."""
    disabled = get_disabled_maps()
    terr = [m for m in ALL_TERRITORY_MAP_KEYS if m not in disabled]
    clas = [m for m in ALL_CLASSIC_MAP_KEYS if m not in disabled]
    return (terr or list(ALL_TERRITORY_MAP_KEYS)), (clas or list(ALL_CLASSIC_MAP_KEYS))


def get_enabled_base_mask() -> int:
    """Bitmask of base maps that have at least one enabled variant (Territory or Classic)."""
    disabled = get_disabled_maps()
    mask = 0
    for idx, k in enumerate(ALL_BASE_KEYS):
        if f"{k}_territory" not in disabled or k not in disabled:
            mask |= 1 << idx
    return mask or ALL_MAPS_MASK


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


def mask_to_hex(mask: int) -> str:
    m = int(mask) & ALL_MAPS_MASK
    if m == 0:
        m = ALL_MAPS_MASK
    return f"{m:04x}"


def parse_mask_value(raw_mask: Any) -> int | None:
    if raw_mask is None:
        return None
    if isinstance(raw_mask, int):
        v = raw_mask & ALL_MAPS_MASK
        return v if v else ALL_MAPS_MASK
    s = str(raw_mask).strip().lower()
    if not s:
        return None
    try:
        if s.startswith("0x"):
            v = int(s, 16)
        elif all(c in "0123456789abcdef" for c in s) and (any(c in "abcdef" for c in s) or len(s) == 4):
            v = int(s, 16)
        else:
            v = int(s, 10)
        v &= ALL_MAPS_MASK
        return v if v else ALL_MAPS_MASK
    except ValueError:
        return None


def maps_list_to_mask(maps: list[str] | set[str] | tuple[str, ...] | None) -> int:
    if not maps:
        return ALL_MAPS_MASK
    mask = 0
    for item in maps:
        norm = normalize_preferred_map(item)
        if norm == "random":
            return ALL_MAPS_MASK
        idx = BATTLEFIELD_BIT_INDEX.get(norm)
        if idx is not None:
            mask |= 1 << idx
    return mask or ALL_MAPS_MASK


def mask_to_maps_list(mask: int) -> list[str]:
    m = int(mask) & ALL_MAPS_MASK
    if m == 0:
        m = ALL_MAPS_MASK
    return [k for idx, k in enumerate(ALL_BASE_KEYS) if (m & (1 << idx))]


def _strip_accents(s: str) -> str:
    return (
        s.replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
        .replace("ü", "u")
        .replace("ñ", "n")
    )


def normalize_preferred_map(raw: Any) -> str:
    """
    Normalizes any single map selector (English/Russian/Spanish name, base key, or `*_territory` key)
    into either `"random"` or one of the 16 canonical base keys (e.g. `"oasis"`, `"changban"`).
    """
    s = str(raw or "").strip().lower()
    if not s or s in (
        "random", "any", "all", "auto",
        "случайная", "случайно", "любая", "все", "рандом",
        "aleatorio", "aleatoria", "todos", "todas", "cualquiera", "0",
    ):
        return "random"
    base = s[:-10] if s.endswith("_territory") else s
    if base in BATTLEFIELD_BY_KEY:
        return base
    s_clean = s.replace("-", " ").replace("_", " ")
    s_ascii = _strip_accents(s_clean)
    for m in VERIFIED_BATTLEFIELDS:
        k_clean = m["key"].replace("_", " ")
        ru = m["name_ru"].lower()
        en = m["name_en"].lower()
        es = m["name_es"].lower()
        es_ascii = _strip_accents(es)
        if s_clean in (k_clean, ru, en, es) or s_ascii in (k_clean, en, es_ascii):
            return m["key"]
    for m in VERIFIED_BATTLEFIELDS:
        k_clean = m["key"].replace("_", " ")
        ru = m["name_ru"].lower()
        en = m["name_en"].lower()
        es_ascii = _strip_accents(m["name_es"].lower())
        if (
            ru.startswith(s_clean)
            or en.startswith(s_clean)
            or k_clean.startswith(s_clean)
            or es_ascii.startswith(s_ascii)
            or s_clean in ru
            or s_clean in en
            or s_ascii in es_ascii
        ):
            return m["key"]
    return "random"


def normalize_preferred_maps(
    raw_maps: Any = None,
    raw_mask: Any = None,
    raw_single: Any = None,
) -> tuple[list[str], int]:
    """
    Unified multi-map normalizer accepting:
      - `raw_mask`: hex `"0006"` or int `6`
      - `raw_maps`: list `["oasis", "changban"]` or comma-separated string `"oasis, changban"`
      - `raw_single`: legacy `"random"` or `"oasis"`
    Returns `(canonical_selected_base_keys, bitmask_int)`. Always selects >= 1 map.
    """
    if raw_mask is not None:
        m = parse_mask_value(raw_mask)
        if m is not None:
            return mask_to_maps_list(m), m

    if raw_maps is not None:
        if isinstance(raw_maps, str):
            raw_items = [p.strip() for p in raw_maps.replace(";", ",").split(",") if p.strip()]
        elif isinstance(raw_maps, (list, tuple, set)):
            raw_items = list(raw_maps)
        else:
            raw_items = []
        if not raw_items:
            return list(ALL_BASE_KEYS), ALL_MAPS_MASK
        mask = maps_list_to_mask(raw_items)
        return mask_to_maps_list(mask), mask

    if raw_single is not None:
        norm = normalize_preferred_map(raw_single)
        if norm == "random":
            return list(ALL_BASE_KEYS), ALL_MAPS_MASK
        mask = 1 << BATTLEFIELD_BIT_INDEX[norm]
        return [norm], mask

    return list(ALL_BASE_KEYS), ALL_MAPS_MASK


def map_display_name(map_key: str, lang: str = "ru") -> str:
    s = str(map_key or "").strip().lower()
    if not s or s == "random":
        if lang == "ru":
            return "Случайная"
        if lang == "es":
            return "Aleatoria"
        return "Random"
    is_terr = s.endswith("_territory")
    base = s[:-10] if is_terr else s
    info = BATTLEFIELD_BY_KEY.get(base)
    if not info:
        return map_key
    if lang == "ru":
        return info["name_ru"]
    if lang == "es":
        return info["name_es"]
    return info["name_en"]


def get_public_maps_payload() -> list[dict[str, Any]]:
    """Structured map list exposed by `/api/server/info` for TWA Launcher & tools."""
    disabled = get_disabled_maps()
    out: list[dict[str, Any]] = []
    for idx, m in enumerate(VERIFIED_BATTLEFIELDS):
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
                "bit": idx,
                "name_ru": m["name_ru"],
                "name_en": m["name_en"],
                "name_es": m["name_es"],
                "hidden_unlock": bool(m["hidden_unlock"]),
                "modes": modes,
            }
        )
    return out

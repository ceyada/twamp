"""
Dynamic Runtime Shop & Monetization Config Overlay (`server/shop_runtime.py`)

Allows server administrators on ANY OS (Linux / Docker / Windows) to edit `server/shop_config.json`
to change VIP prices, create/edit custom Shop Bundles, tune currency conversion rates, and pick
Featured / Promotion items WITHOUT needing `wad.pack` or touching Python code!
"""

import hashlib
import json
import os
from typing import Any

from server.config import DATA_DIR, SERVER_DIR

SHOP_CONFIG_PATH = os.path.join(SERVER_DIR, "shop_config.json")
ECONOMY_CONFIG_PATH = os.path.join(SERVER_DIR, "economy_config.json")

_CACHE_SIG: tuple[int, int, int, int] | None = None
_RUNTIME_FILES: dict[str, bytes] = {}
_RUNTIME_PO_OVERRIDES: dict[str, dict[str, Any]] = {}


def load_economy_config() -> dict[str, Any]:
    if not os.path.exists(ECONOMY_CONFIG_PATH):
        return {}
    try:
        with open(ECONOMY_CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_economy_config(new_cfg: dict[str, Any]) -> dict[str, Any]:
    global _CACHE_SIG
    with open(ECONOMY_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(new_cfg, f, indent=2, ensure_ascii=False)
    _CACHE_SIG = None
    ensure_runtime_overlay()
    return load_economy_config()


def invalidate_runtime_overlay() -> None:
    global _CACHE_SIG
    _CACHE_SIG = None
    ensure_runtime_overlay()


def load_shop_config() -> dict[str, Any]:
    if not os.path.exists(SHOP_CONFIG_PATH):
        return {}
    try:
        with open(SHOP_CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_shop_config(new_cfg: dict[str, Any]) -> dict[str, Any]:
    global _CACHE_SIG
    with open(SHOP_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(new_cfg, f, indent=2, ensure_ascii=False)
    _CACHE_SIG = None
    ensure_runtime_overlay()
    return load_shop_config()


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def ensure_runtime_overlay() -> None:
    """
    Rebuilds in-memory `packages.json`, `catalogue.json`, `live.versions.json` and PO action
    overrides whenever `shop_config.json` or base `catalogue.json` changes on disk.
    """
    global _CACHE_SIG, _RUNTIME_FILES, _RUNTIME_PO_OVERRIDES

    cat_path = os.path.join(DATA_DIR, "catalogue.json")
    pkg_path = os.path.join(DATA_DIR, "packages.json")
    ver_path = os.path.join(DATA_DIR, "live.versions.json")
    meta_path = os.path.join(DATA_DIR, "server_catalog_meta.json")
    if not (os.path.exists(cat_path) and os.path.exists(pkg_path) and os.path.exists(meta_path)):
        return

    sc_mtime = int(os.path.getmtime(SHOP_CONFIG_PATH)) if os.path.exists(SHOP_CONFIG_PATH) else 0
    ec_mtime = int(os.path.getmtime(ECONOMY_CONFIG_PATH)) if os.path.exists(ECONOMY_CONFIG_PATH) else 0
    cat_mtime = int(os.path.getmtime(cat_path))
    from server.config import SERVER_CONFIG_PATH, load_server_config
    srv_mtime = int(os.path.getmtime(SERVER_CONFIG_PATH)) if os.path.exists(SERVER_CONFIG_PATH) else 0
    sig = (sc_mtime, ec_mtime, cat_mtime, srv_mtime)
    if _CACHE_SIG == sig:
        return

    shop_cfg = load_shop_config()
    econ_cfg = load_economy_config()
    srv_cfg = load_server_config()
    if not shop_cfg and not econ_cfg:
        _CACHE_SIG = sig
        _RUNTIME_FILES = {}
        _RUNTIME_PO_OVERRIDES = {}
        return

    meta = _load_json(meta_path)
    currencies = meta.get("currencies", {})
    GOLD_ID = int(currencies["gold_cents"])
    SILVER_ID = int(currencies["silver_cents"])
    FREE_XP_ID = int(currencies["free_xp_cents"])
    PREM_ID = int(currencies["premium_one_minute"])

    catalogue = _load_json(cat_path)
    packages = _load_json(pkg_path)
    versions = _load_json(ver_path) if os.path.exists(ver_path) else {}

    # Preserve non-shop packages (e.g. mission reward packages!)
    mission_pkgs = [
        p for p in packages
        if not (p.get("metadata", {}).get("is_premium_acc_pkg") or p.get("metadata", {}).get("is_shop_bundle"))
    ]

    # Remove old shop package POs so `shop_config.json` is the single source of truth
    old_pkg_pos = {m["po"] for m in catalogue.get("po_package_map", [])}
    pos_list = [p for p in catalogue.get("purchase_options", []) if p.get("id") not in old_pkg_pos]
    po_by_id = {p["id"]: p for p in pos_list}

    new_po_map: list[dict] = []
    new_pkgs: list[dict] = []
    po_overrides: dict[str, dict[str, Any]] = {}

    # 1. VIP / Premium Time packages
    for vp in shop_cfg.get("vip_packages", []):
        name = str(vp.get("name") or "").strip()
        po_id = str(vp.get("po_id") or f"purchase_{name}").strip()
        if not name:
            continue
        days = max(1, int(vp.get("vip_days", 1)))
        mins = days * 1440
        gold_cents = max(0, int(vp.get("gold_cost", 250)) * 100)
        new_pkgs.append(
            {
                "name": name,
                "metadata": {
                    "display_localisation_key": "random_localisation_strings_string_carousel_header_premium_account",
                    "layout_template_to_use": "",
                    "background_image": "",
                    "primary_image_path": "",
                    "secondary_image_path": "",
                    "tertiary_image_path": "",
                    "primary_image_path_slot": 0,
                    "secondary_image_path_slot": 0,
                    "tertiary_image_path_slot": 0,
                    "is_shop_bundle": False,
                    "is_premium_acc_pkg": True,
                    "background_colour": {"r": 212, "g": 175, "b": 55},
                },
                "rewards": [{"item_id": PREM_ID, "quantity": mins, "package_group": "default", "weighting": 1.0}],
            }
        )
        new_po_map.append({"po": po_id, "package": name})
        pos_list.append(
            {
                "id": po_id,
                "currency_item_id": GOLD_ID,
                "currency_quantity": gold_cents,
                "receiving_item_id": PREM_ID,
                "receiving_quantity": mins,
                "allow_from_client": True,
                "is_visible": True,
                "metadata": {
                    "display_in_shop": True,
                    "featured_priority": int(vp.get("featured_priority", -1)),
                    "top_seller_priority": int(vp.get("top_seller_priority", -1)),
                    "promotion_item": bool(vp.get("promotion_item", False)),
                },
            }
        )
        po_overrides[po_id] = {
            "op": "buy_package",
            "package_name": name,
            "currency": "gold_cents",
            "cost": gold_cents,
            "grants": {"vip_minutes": mins},
        }

    # 2. Custom Shop Bundles
    for sb in shop_cfg.get("shop_bundles", []):
        name = str(sb.get("name") or "").strip()
        po_id = str(sb.get("po_id") or f"purchase_{name}").strip()
        if not name:
            continue
        gold_cents = max(0, int(sb.get("gold_cost", 500)) * 100)
        vip_mins = max(0, int(sb.get("vip_days", 0))) * 1440
        sil_cents = max(0, int(sb.get("silver", 0))) * 100
        fxp_cents = max(0, int(sb.get("free_xp", 0))) * 100
        rewards = []
        grants: dict[str, int] = {}
        if vip_mins > 0:
            rewards.append({"item_id": PREM_ID, "quantity": vip_mins, "package_group": "default", "weighting": 1.0})
            grants["vip_minutes"] = vip_mins
        if sil_cents > 0:
            rewards.append({"item_id": SILVER_ID, "quantity": sil_cents, "package_group": "default", "weighting": 1.0})
            grants["silver_cents"] = sil_cents
        if fxp_cents > 0:
            rewards.append({"item_id": FREE_XP_ID, "quantity": fxp_cents, "package_group": "default", "weighting": 1.0})
            grants["free_xp_cents"] = fxp_cents
        if not rewards:
            continue
        loc_key = str(sb.get("loc_key") or "package_booster_bundle")
        new_pkgs.append(
            {
                "name": name,
                "metadata": {
                    "display_localisation_key": loc_key,
                    "layout_template_to_use": "",
                    "background_image": "",
                    "primary_image_path": "",
                    "secondary_image_path": "",
                    "tertiary_image_path": "",
                    "primary_image_path_slot": 0,
                    "secondary_image_path_slot": 0,
                    "tertiary_image_path_slot": 0,
                    "is_shop_bundle": True,
                    "is_premium_acc_pkg": False,
                    "background_colour": {"r": 212, "g": 175, "b": 55},
                },
                "rewards": rewards,
            }
        )
        new_po_map.append({"po": po_id, "package": name})
        first_rew = rewards[0]
        pos_list.append(
            {
                "id": po_id,
                "currency_item_id": GOLD_ID,
                "currency_quantity": gold_cents,
                "receiving_item_id": first_rew["item_id"],
                "receiving_quantity": first_rew["quantity"],
                "allow_from_client": True,
                "is_visible": True,
                "metadata": {
                    "display_in_shop": True,
                    "featured_priority": int(sb.get("featured_priority", -1)),
                    "top_seller_priority": int(sb.get("top_seller_priority", -1)),
                    "promotion_item": bool(sb.get("promotion_item", False)),
                },
            }
        )
        po_overrides[po_id] = {
            "op": "buy_package",
            "package_name": name,
            "currency": "gold_cents",
            "cost": gold_cents,
            "grants": grants,
        }

    # 3. Currency Conversion Rate overrides
    conv = shop_cfg.get("conversion_rates") or {}
    if "silver_per_1_gold" in conv and "convert_gold_cents_to_silver_cents" in po_by_id:
        rate_cents = max(100, int(conv["silver_per_1_gold"]) * 100)
        po_by_id["convert_gold_cents_to_silver_cents"]["receiving_quantity"] = rate_cents
        po_overrides["convert_gold_cents_to_silver_cents"] = {
            "op": "convert_currency",
            "src": "gold_cents",
            "src_qty": 100,
            "dst": "silver_cents",
            "rate": rate_cents,
            "extra_curr": "",
            "extra_cost": 0,
        }
    if "free_xp_per_1_gold" in conv and "convert_gold_cents_to_free_xp_cents" in po_by_id:
        fxp_per_gold = max(1, int(conv["free_xp_per_1_gold"]))
        rate_cents = fxp_per_gold * 100
        po_by_id["convert_gold_cents_to_free_xp_cents"]["receiving_quantity"] = rate_cents
        po_overrides["convert_gold_cents_to_free_xp_cents"] = {
            "op": "convert_currency",
            "src": "gold_cents",
            "src_qty": 100,
            "dst": "free_xp_cents",
            "rate": rate_cents,
            "extra_curr": "",
            "extra_cost": 0,
        }
        # Keep `SHOP -> XP CONVERSION` child PO (`100 / gold_cents_per_xp = fxp_per_gold`) in sync!
        gold_cents_per_xp = max(1, round(100 / fxp_per_gold))
        if "convert_unit_xp_cents_to_free_xp_cents_gold" in po_by_id:
            po_by_id["convert_unit_xp_cents_to_free_xp_cents_gold"]["currency_quantity"] = gold_cents_per_xp
        if "convert_unit_xp_cents_to_free_xp_cents" in po_by_id:
            po_overrides["convert_unit_xp_cents_to_free_xp_cents"] = {
                "op": "convert_currency",
                "src": "unit_xp_cents",
                "src_qty": 100,
                "dst": "free_xp_cents",
                "rate": 100,
                "extra_curr": "gold_cents",
                "extra_cost": gold_cents_per_xp,
            }

    # 4. Featured Showcase overrides (Promotion Commander, Featured Commanders, Top Sellers)
    showcase = shop_cfg.get("featured_showcase") or {}
    promo_cmd = str(showcase.get("promotion_commander") or "rom_caesar")
    feat_cmds = {str(c): i + 1 for i, c in enumerate(showcase.get("featured_commanders") or [])}
    top_cmds = {str(c): i + 1 for i, c in enumerate(showcase.get("top_seller_commanders") or [])}
    if showcase:
        for ckey in meta.get("commanders", {}).keys():
            for suffix in ("free_xp_cents", "gold_cents"):
                p = po_by_id.get(f"purchase_{ckey}_{suffix}")
                if p is not None:
                    p["metadata"] = {
                        "display_in_shop": True,
                        "promotion_item": (ckey == promo_cmd),
                        "featured_priority": feat_cmds.get(ckey, -1),
                        "top_seller_priority": top_cmds.get(ckey, -1),
                    }

    # 4.5 Ensure ALL Backgrounds (scenes), Portraits, Unit Dyes (colour packs), and Commander Skins
    #     have `display_in_shop: True` so `SHOP -> COSMETICS` (`0x10d8ea70` / `0x10bc4b50`) displays every item!
    for p in pos_list:
        pid = str(p.get("id") or "")
        if (
            pid.startswith("purchase_scene")
            or pid.startswith("purchase_arena_portraits:")
            or pid.startswith("purchase_colour_pack_")
            or pid.startswith("purchase_skin_")
        ):
            md = p.get("metadata")
            if not isinstance(md, dict):
                md = {}
            if not md.get("display_in_shop"):
                md["display_in_shop"] = True
                p["metadata"] = md

    # 4.6 Live `economy_config.json` Tier I-X Price Overlay (works instantly on ANY OS without `wad.pack`!)
    if econ_cfg:
        pm = max(0.05, float(econ_cfg.get("price_multiplier", 1.0)))
        u_xp_t = econ_cfg.get("unit_unlock_xp_by_tier") or {}
        u_sil_t = econ_cfg.get("unit_silver_cost_by_tier") or {}
        u_rep_t = econ_cfg.get("unit_replenish_full_silver_by_tier") or {}
        eq_xp_t = econ_cfg.get("equipment_xp_by_tier") or {}
        eq_sil_t = econ_cfg.get("equipment_silver_by_tier") or {}
        cmd_xp_t = econ_cfg.get("commander_tier_xp_by_tier") or {}
        con_sil_t = econ_cfg.get("consumable_silver_by_tier") or {}
        con_gld_t = econ_cfg.get("consumable_gold_by_tier") or {}
        prem_rep_fac = float(econ_cfg.get("premium_unit_replenish_factor", 0.25))

        meta_units = meta.get("units") or {}
        meta_cons = meta.get("consumables") or {}
        base_actions = meta.get("po_actions") or {}

        for pid, p_obj in po_by_id.items():
            if pid in po_overrides:
                continue
            act = base_actions.get(pid)
            if not isinstance(act, dict):
                continue
            op = act.get("op")
            new_cost: int | None = None

            if op == "unlock_unit":
                uinfo = meta_units.get(act.get("unit_key", ""), {})
                t_str = str(uinfo.get("tier", 1))
                if t_str in u_xp_t and int(act.get("cost", 0)) > 0:
                    new_cost = max(100, int(round(int(u_xp_t[t_str]) * pm)) * 100)
            elif op == "buy_unit":
                uinfo = meta_units.get(act.get("unit_key", ""), {})
                t_str = str(uinfo.get("tier", 1))
                if act.get("currency") == "silver_cents" and t_str in u_sil_t and int(act.get("cost", 0)) > 0:
                    new_cost = max(100, int(round(int(u_sil_t[t_str]) * pm)) * 100)
            elif op == "unlock_commander_tier":
                t_str = str(act.get("tier", 1))
                if t_str in cmd_xp_t and int(act.get("cost", 0)) > 0:
                    new_cost = max(100, int(round(int(cmd_xp_t[t_str]) * pm)) * 100)
            elif op == "unlock_equipment":
                uinfo = meta_units.get(act.get("unit_key", ""), {})
                t_str = str(uinfo.get("tier", 1))
                if t_str in eq_xp_t and int(act.get("cost", 0)) > 0:
                    new_cost = max(100, int(round(int(eq_xp_t[t_str]) * pm)) * 100)
            elif op == "buy_equipment":
                uinfo = meta_units.get(act.get("unit_key", ""), {})
                t_str = str(uinfo.get("tier", 1))
                if t_str in eq_sil_t and int(act.get("cost", 0)) > 0:
                    new_cost = max(100, int(round(int(eq_sil_t[t_str]) * pm)) * 100)
            elif op in ("buy_consumable", "refund_consumable"):
                cinfo = meta_cons.get(act.get("consumable_key", ""), {})
                t_str = str(cinfo.get("tier", 1))
                is_gold = str(p_obj.get("currency_item_id")) == str(GOLD_ID)
                tbl = con_gld_t if is_gold else con_sil_t
                if t_str in tbl and int(act.get("cost", act.get("refund", 0))) > 0:
                    new_cost = max(100, int(round(int(tbl[t_str]) * pm)) * 100)
            elif op in ("replenish_unit", "refund_unit"):
                uinfo = meta_units.get(act.get("unit_key", ""), {})
                t_str = str(uinfo.get("tier", 1))
                max_str = max(1, int(uinfo.get("max_strength", 100)))
                if t_str in u_rep_t and int(act.get("cost_per_man", act.get("refund_per_man", 0))) > 0:
                    full_sil = float(u_rep_t[t_str]) * pm * (prem_rep_fac if uinfo.get("is_premium") else 1.0)
                    per_man = max(1, int(round((full_sil * 100.0) / max_str)))
                    new_cost = per_man

            if new_cost is not None:
                if op == "refund_consumable":
                    p_obj["receiving_quantity"] = new_cost
                    ov = dict(act)
                    ov["refund"] = new_cost
                    po_overrides[pid] = ov
                elif op == "refund_unit":
                    p_obj["receiving_quantity"] = new_cost
                    ov = dict(act)
                    ov["refund_per_man"] = new_cost
                    po_overrides[pid] = ov
                elif op == "replenish_unit":
                    p_obj["currency_quantity"] = new_cost
                    ov = dict(act)
                    ov["cost_per_man"] = new_cost
                    po_overrides[pid] = ov
                else:
                    p_obj["currency_quantity"] = new_cost
                    ov = dict(act)
                    ov["cost"] = new_cost
                    po_overrides[pid] = ov

    # 4.7 Live Battle Maps Pool Overlay (`maps.json`) from `server_config.json -> maps_pool`
    maps_bytes: bytes | None = None
    maps_path = os.path.join(DATA_DIR, "maps.json")
    if os.path.exists(maps_path):
        maps_doc = _load_json(maps_path)
        mp_cfg = srv_cfg.get("maps_pool") or {}
        disabled_maps = set(mp_cfg.get("disabled_maps") or [])
        default_map = str(mp_cfg.get("default_map") or "").strip()
        if disabled_maps or default_map:
            mlist = [m for m in (maps_doc.get("maps") or []) if m.get("key") not in disabled_maps]
            if not mlist:
                mlist = list(maps_doc.get("maps") or [])
            if default_map:
                mlist.sort(key=lambda m: (0 if m.get("key") == default_map else 1, m.get("key", "")))
            maps_doc["maps"] = mlist
        maps_bytes = json.dumps(maps_doc, separators=(",", ":")).encode("utf-8")

    final_pkgs = new_pkgs + mission_pkgs
    final_cat = {"po_package_map": new_po_map, "purchase_options": pos_list}

    pkg_bytes = json.dumps(final_pkgs, separators=(",", ":")).encode("utf-8")
    cat_bytes = json.dumps(final_cat, separators=(",", ":")).encode("utf-8")

    h = hashlib.md5(pkg_bytes + cat_bytes + (maps_bytes or b"")).hexdigest()[:16]
    versions["hash"] = h
    ver_bytes = json.dumps(versions, indent=2).encode("utf-8")

    _RUNTIME_FILES = {
        "packages.json": pkg_bytes,
        "catalogue.json": cat_bytes,
        "live.versions.json": ver_bytes,
        "live.json": ver_bytes,
        "versions.json": ver_bytes,
    }
    if maps_bytes is not None:
        _RUNTIME_FILES["maps.json"] = maps_bytes
    _RUNTIME_PO_OVERRIDES = po_overrides
    _CACHE_SIG = sig


def get_runtime_file_bytes(filename: str) -> bytes | None:
    ensure_runtime_overlay()
    return _RUNTIME_FILES.get(filename)


def get_runtime_po_action(po_id: str) -> dict[str, Any] | None:
    ensure_runtime_overlay()
    return _RUNTIME_PO_OVERRIDES.get(po_id)

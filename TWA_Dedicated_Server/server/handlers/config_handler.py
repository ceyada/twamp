"""
Dynamic Stack Config, Server List & Game Data Handler (`server/handlers/config_handler.py`)

Key guarantees:
  1. Dynamically resolves `<ip>:<port>` from `request.headers.get("Host")` (or `server_config.json`),
     so clients connecting over `127.0.0.1`, LAN (`192.168.x.x`), Radmin VPN (`26.x.x.x`),
     Hamachi (`25.x.x.x`), or WAN IP automatically receive matching HTTP, XMPP (`5222`),
     UDP Pinger (`55563`), and TCP Relay (`55564`) hosts!
  2. Returns `"stack": "local"` so `game.dll` natively uses plain HTTP (`0x10bd658a`) and
     plain TCP XMPP (`use_tls = 0` at `0x10c23d0c` & `0x10c23e65`).
  3. Serves all 16 authentic game-data JSON files generated from `wad.pack` (`catalogue.json`,
     `mappings.json`, `validation.json`, `defaults.json`, `packages.json`, `game_config.json`,
     `maps.json`, `live.versions.json`, `rules_engine_*.json`, `discounts_*.json`, `triggers_*.json`).
"""

import json
import os
from aiohttp import web

from server.config import DATA_DIR, load_server_config, resolve_public_host
from server.shop_runtime import get_runtime_file_path


def _resolve_json_file_path(filename: str) -> str | None:
    # Prevent path traversal while streaming directly from OS page cache via FileResponse (0 MB Python RAM!)
    safe = os.path.basename(filename)
    if not safe or safe != filename:
        return None
    path = os.path.join(DATA_DIR, safe)
    return path if os.path.isfile(path) else None


def _json_file_response(path: str) -> web.StreamResponse:
    return web.FileResponse(path, headers={"Content-Type": "application/json; charset=utf-8"})


def build_dynamic_stack_obj(request: web.Request) -> dict:
    cfg = load_server_config()
    host, port = resolve_public_host(request.headers.get("Host"))
    host_port = f"{host}:{port}"
    region_id = str(cfg.get("region", "global"))
    region_obj = {
        "id": region_id,
        "description": str(cfg.get("server_name", "Open Server")),
        "wgni": f"http://{host_port}",
        "xmpp": host,
        "xmpp_jid_domain": host,
        "image_url": f"http://{host_port}/images",
        "shop_url": f"http://{host_port}/shop",
    }
    return {
        "stack": "local",
        "domain": host_port,
        "config_domain": host_port,
        "spa_game_id": "67",
        "twas_url": host_port,
        "twas_url_with_schema": f"http://{host_port}",
        "aws_s3_host": host_port,
        "aws_region": "us-east-1",
        "fake_auth": False,
        "easy_anti_cheat": False,
        "game_data_s3_bucket": f"{host_port}/twa-game-data.{host_port}",
        "battle_results_s3_bucket": f"{host_port}/twa-battle-results.{host_port}",
        "xmpp": host,
        "xmpp_host": host,
        "xmpp_jid_domain": host,
        "regions": [region_obj],
    }


async def handle_gameid_registry(request: web.Request) -> web.Response:
    return web.json_response(build_dynamic_stack_obj(request))


async def handle_stack_config(request: web.Request) -> web.Response:
    return web.json_response(build_dynamic_stack_obj(request))


async def handle_public_server_list(request: web.Request) -> web.Response:
    """
    `CAMM /public/server_list` (`0x10be1540`):
    Must return `relay_server_list` pointing to `<host>:<ping_udp_port>` (`55563`)
    plus `game_modes` enabling `"pvp"`, `"pve"`, and `"custom"` across Tiers 1..10!
    """
    cfg = load_server_config()
    host, _ = resolve_public_host(request.headers.get("Host"))
    relay = request.app.get("relay")
    ping_port = int(getattr(relay, "udp_port", cfg.get("ping_udp_port", 55563)))
    region = str(cfg.get("region", "global"))
    all_tiers = list(range(1, 11))

    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "relay_server_list": [
                {
                    "host": f"{host}:{ping_port}",
                    "region": region,
                }
            ],
            "game_modes": [
                {
                    "name": "pvp",
                    "game_mode": "pvp",
                    "enabled": True,
                    "max_party_size": 4,
                    "party_max_size": 4,
                    "min_tier": 1,
                    "max_tier": 10,
                    "allowed_tiers": all_tiers,
                },
                {
                    "name": "pve",
                    "game_mode": "pve",
                    "enabled": True,
                    "max_party_size": 4,
                    "party_max_size": 4,
                    "min_tier": 1,
                    "max_tier": 10,
                    "allowed_tiers": all_tiers,
                },
                {
                    "name": "custom",
                    "game_mode": "custom",
                    "enabled": True,
                    "max_party_size": 10,
                    "party_max_size": 10,
                    "min_tier": 1,
                    "max_tier": 10,
                    "allowed_tiers": all_tiers,
                },
            ],
        }
    )


async def handle_public_config(request: web.Request) -> web.Response:
    name = request.match_info.get("name", "netease").replace(".json", "")
    if name == "server_list":
        return await handle_public_server_list(request)

    stack_obj = build_dynamic_stack_obj(request)
    if name in ("netease", "steam", "wg", "china"):
        return web.json_response([stack_obj])
    if name in ("stack_config", "live", "local"):
        return web.json_response(stack_obj)

    rt_path = get_runtime_file_path(f"{name}.json")
    if rt_path is not None:
        return _json_file_response(rt_path)

    disk_path = _resolve_json_file_path(f"{name}.json")
    if disk_path is not None:
        return _json_file_response(disk_path)
    return web.json_response(stack_obj)


async def handle_game_data_file(request: web.Request) -> web.StreamResponse:
    """
    Serves `/twa-game-data.local/<file>.json` and root `/<file>.json` directly from
    `.runtime_cache/` or `server/data/` via `web.FileResponse` (zero Python RAM copy!).
    """
    req_path = request.path.rstrip("/")
    basename = req_path.split("/")[-1]
    if not basename.endswith(".json"):
        basename = f"{basename}.json"

    if basename == "versions.json":
        basename = "live.versions.json"

    # Dynamic runtime overlay from `shop_config.json` (VIP prices, custom bundles, showcase, rates)
    rt_path = get_runtime_file_path(basename)
    if rt_path is not None:
        return _json_file_response(rt_path)

    disk_path = _resolve_json_file_path(basename)
    if disk_path is not None:
        return _json_file_response(disk_path)

    # Match prefix if client requested e.g. `rules_engine_live.json` or `catalogue_0.json`
    for candidate in (
        "live.versions.json",
        "catalogue.json",
        "mappings.json",
        "validation.json",
        "defaults.json",
        "packages.json",
        "game_config.json",
        "maps.json",
        "rules_engine_0.json",
        "discounts_0.json",
        "triggers_0.json",
    ):
        stem = candidate.replace("_0.json", "").replace("live.", "").replace(".json", "")
        if stem in basename:
            cand_rt = get_runtime_file_path(candidate)
            if cand_rt is not None:
                return _json_file_response(cand_rt)
            cand_disk = _resolve_json_file_path(candidate)
            if cand_disk is not None:
                return _json_file_response(cand_disk)

    return web.json_response({}, status=200)

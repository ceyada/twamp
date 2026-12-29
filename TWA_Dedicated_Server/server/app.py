"""
Total War: Arena — Unified HTTP Application Router (`server/app.py`)
"""

import hashlib
import logging
import os
from aiohttp import web

from server.config import BASE_DIR, load_server_config
import server.db.database as db_mod
from server.handlers.auth_handler import (
    handle_api_account_me,
    handle_api_login,
    handle_api_match_prefs,
    handle_api_register,
    handle_api_server_info,
    handle_api_set_active_player,
    handle_api_verify_password,
    handle_game_auth,
    handle_netease_id_lookup,
    handle_queue_modes_rpc,
    handle_tnc,
    handle_twa_mod_status,
    read_json_body,
    resolve_request_user,
)
from server.handlers.casa_handler import (
    handle_battle_results,
    handle_casa_check,
    handle_casa_enroll,
    handle_casa_event,
)
from server.handlers.config_handler import (
    build_dynamic_stack_obj,
    handle_game_data_file,
    handle_gameid_registry,
    handle_public_config,
    handle_public_server_list,
    handle_stack_config,
)
from server.handlers.custom_battle_handler import (
    CustomBattleManager,
    handle_cg_battle_check,
    handle_cg_create,
    handle_cg_get_games,
    handle_cg_join,
    handle_cg_leave_or_destroy,
    handle_cg_modify,
    handle_cg_start_game,
    handle_get_lobby_room,
)
from server.handlers.mm_party_handler import (
    MatchmakingAndPartyManager,
    handle_cancel_matchmake,
    handle_check_dispatch,
    handle_create_party,
    handle_force_queue,
    handle_invite_to_party,
    handle_matchmake,
    handle_party_member_mgmt,
    handle_party_ready_toggle,
    handle_reconnect_to_party,
    handle_respond_party_invite,
)
from server.handlers.mods_handler import (
    handle_client_lua_download,
    handle_mod_download,
    handle_mods_manifest,
)
from server.handlers.admin_v2_handler import (
    handle_admin2_asset,
    handle_admin2_audit,
    handle_admin2_backup_db,
    handle_admin2_broadcast,
    handle_admin2_client_lua_get,
    handle_admin2_client_lua_save,
    handle_admin2_dashboard,
    handle_admin2_economy_get,
    handle_admin2_economy_rebuild,
    handle_admin2_economy_save,
    handle_admin2_logs,
    handle_admin2_maintenance_get,
    handle_admin2_maintenance_run,
    handle_admin2_maintenance_save,
    handle_admin2_security_bans,
    handle_admin2_security_unban,
    handle_admin2_updates_apply,
    handle_admin2_updates_check,
    handle_admin2_updates_config,
    handle_admin2_updates_get,
    handle_admin2_maps_get,
    handle_admin2_maps_save,
    handle_admin2_mods_build,
    handle_admin2_mods_delete,
    handle_admin2_mods_inspect,
    handle_admin2_mods_list,
    handle_admin2_mods_meta,
    handle_admin2_mods_upload,
    handle_admin2_news_create,
    handle_admin2_news_delete,
    handle_admin2_news_list,
    handle_admin2_page,
    handle_admin2_player_ban,
    handle_admin2_player_commander,
    handle_admin2_player_create,
    handle_admin2_player_delete,
    handle_admin2_player_detail,
    handle_admin2_player_kick,
    handle_admin2_player_password,
    handle_admin2_player_profile_action,
    handle_admin2_player_unban,
    handle_admin2_player_unit,
    handle_admin2_player_update,
    handle_admin2_players_list,
    handle_admin2_plugin_delete,
    handle_admin2_plugin_get,
    handle_admin2_plugin_reload,
    handle_admin2_plugin_save,
    handle_admin2_plugin_toggle,
    handle_admin2_plugins_list,
)
from server.plugin_manager import plugin_manager
from server.handlers.monetization_handler import (
    handle_admin_config_get,
    handle_admin_config_save,
    handle_admin_donations,
    handle_admin_grant,
    handle_admin_overview,
    handle_admin_players,
    handle_admin_promos_create,
    handle_admin_promos_delete,
    handle_admin_promos_list,
    handle_api_promo_redeem,
    handle_store_catalog,
    handle_web_admin,
    handle_web_shop,
    handle_webhook_donate,
    handle_webhook_freekassa,
    handle_webhook_yookassa,
)
from server.handlers.profile_handler import (
    handle_event_dispatch,
    handle_friends_action,
    handle_missions,
    handle_news,
    handle_profile,
    handle_property,
    handle_tutorial_progress,
)
from server.handlers.replays_leaderboard_handler import (
    handle_list_replays,
    handle_player_percentile,
    handle_promo_or_report,
    handle_replay_header,
    handle_replay_stream_stub,
    handle_set_favourite,
    handle_top_players,
)

logger = logging.getLogger("twa.http")


@web.middleware
async def logging_and_cors_middleware(request: web.Request, handler):
    if (
        request.body_exists
        and request.path not in ("/api/status", "/api/server/info", "/api/server/status")
        and not (request.content_type or "").lower().startswith("multipart/")
    ):
        try:
            raw = await request.read()
            request["_raw_body"] = raw
            if raw and (b"minidump" in raw or b"stackdump" in raw or "upload_link" in request.path):
                with open(os.path.join(BASE_DIR, "last_crash.json"), "wb") as fc:
                    fc.write(raw)
                logger.warning(f"[CRASH REPORT] Saved client crash dump from {request.path}")
        except Exception:
            pass

    if os.environ.get("TWA_LOG_STATUS") == "1" or request.path not in ("/api/status", "/api/server/info", "/api/server/status", "/healthcheck"):
        logger.info(f"[{request.method}] {request.rel_url}")

    if request.method == "OPTIONS":
        response = web.Response(status=200)
    else:
        try:
            response = await handler(request)
        except web.HTTPException as ex:
            response = ex
        except Exception as e:
            logger.exception(f"Unhandled error in {request.path}: {e}")
            response = web.json_response({"status": "error", "message": str(e)}, status=500)

    if response.status >= 400 and request.path not in ("/api/status", "/api/server/info", "/api/server/status", "/healthcheck"):
        logger.warning(f"[{request.method}] {request.rel_url} -> HTTP {response.status}")

    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "*"
    return response


async def handle_healthcheck(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def handle_regions(request: web.Request) -> web.Response:
    cfg = load_server_config()
    reg = str(cfg.get("region", "global"))
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "region": reg,
            "regions": [{"id": reg, "name": cfg.get("server_name", "Open Server"), "ping": 15}],
        }
    )


async def handle_upload_link(request: web.Request) -> web.Response:
    stack_obj = build_dynamic_stack_obj(request)
    base_url = stack_obj["twas_url_with_schema"]
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "url": f"{base_url}/dummy_upload",
            "upload_url": f"{base_url}/dummy_upload",
        }
    )


async def handle_dummy_upload(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "result": "ok"})


async def handle_s3_object(request: web.Request) -> web.Response:
    """
    Generic AWS S3-compatible bucket object handler (`PUT`/`GET`/`HEAD`/`DELETE`)
    for `user-storage/<uid>/blob` AND `carpg-replays/<key>`!
    Persists client settings blobs (`selected_frontend_scene_id`, `dont_show_news_ids`,
    `has_tutorial_start_msg_seen`, `achievements`) and battle replay chunks with `200 OK`!
    """
    bucket = str(request.match_info.get("bucket") or "user-storage").strip("/").replace("..", "")
    key = str(request.match_info.get("key") or "").lstrip("/").replace("..", "")
    if not key:
        uid = str(request.match_info.get("uid") or "10001")
        if not uid.isdigit():
            return web.Response(status=400, text="Invalid user id")
        key = f"{uid}/blob"

    safe_rel = os.path.normpath(os.path.join(bucket, key))
    if safe_rel.startswith("..") or os.path.isabs(safe_rel):
        return web.Response(status=400, text="Invalid key")

    blobs_root = os.path.join(os.path.dirname(db_mod.db.db_path), "s3_storage")
    obj_path = os.path.join(blobs_root, safe_rel)
    os.makedirs(os.path.dirname(obj_path), exist_ok=True)

    if request.method == "PUT":
        raw = request.get("_raw_body")
        if raw is None:
            raw = await request.read()
        with open(obj_path, "wb") as f:
            f.write(raw)
        etag = hashlib.md5(raw).hexdigest()
        logger.info(f"[S3 PUT] {bucket}/{key} ({len(raw)} bytes)")
        return web.Response(
            status=200,
            body=b"",
            headers={
                "ETag": f'"{etag}"',
                "x-amz-request-id": "twa-s3-put",
                "Content-Length": "0",
            },
        )

    if request.method in ("GET", "HEAD"):
        if not os.path.exists(obj_path):
            xml_404 = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                f"<Error><Code>NoSuchKey</Code><Message>The specified key does not exist.</Message><Key>{key}</Key></Error>"
            )
            return web.Response(status=404, text=xml_404, content_type="application/xml")
        with open(obj_path, "rb") as f:
            data = f.read()
        # Sanity-check `user-storage/<uid>/blob` binary header (`<II`: version <= 32, entry_count <= 50000)
        # so a corrupted or non-binary blob can NEVER trigger an OOM crash in `0x10b80500`!
        if bucket == "user-storage" and key.endswith("/blob") and len(data) >= 8:
            import struct as _st
            b_ver, b_cnt = _st.unpack_from("<II", data, 0)
            if b_ver > 64 or b_cnt > 50000:
                logger.warning(f"[S3 GET] Ignoring corrupt binary blob {bucket}/{key} (ver={b_ver}, cnt={b_cnt})")
                xml_404 = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    f"<Error><Code>NoSuchKey</Code><Message>The specified key does not exist.</Message><Key>{key}</Key></Error>"
                )
                return web.Response(status=404, text=xml_404, content_type="application/xml")
        etag = hashlib.md5(data).hexdigest()
        return web.Response(
            status=200,
            body=b"" if request.method == "HEAD" else data,
            content_type="application/octet-stream",
            headers={
                "ETag": f'"{etag}"',
                "x-amz-request-id": "twa-s3-get",
                "Content-Length": str(len(data)),
            },
        )

    if request.method == "DELETE":
        if os.path.exists(obj_path):
            os.remove(obj_path)
        return web.Response(status=204)

    return web.Response(status=200)


handle_s3_user_blob = handle_s3_object


async def handle_catch_all(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    user = resolve_request_user(request, body)
    stack_obj = build_dynamic_stack_obj(request)
    uid = str(user["user_id"])
    tok = str(user["token"])
    logger.info(f"[FALLBACK] {request.method} {request.path} -> user {uid}")
    return web.json_response(
        {
            "status": "ok",
            "result": "ok",
            "user_id": uid,
            "twas_user_id": uid,
            "twas_token": tok,
            "access_token": tok,
            **stack_obj,
        }
    )


def create_app(xmpp_server=None, relay_server=None, voice_server=None, beacon_service=None) -> web.Application:
    app = web.Application(middlewares=[logging_and_cors_middleware], client_max_size=256 * 1024 * 1024)
    if xmpp_server is not None:
        app["xmpp"] = xmpp_server
    if relay_server is not None:
        app["relay"] = relay_server
    if voice_server is not None:
        app["voice"] = voice_server
    if beacon_service is not None:
        app["beacon"] = beacon_service

    app["matchmaker"] = MatchmakingAndPartyManager(app)
    app["custom_battles"] = CustomBattleManager(app)
    plugin_manager.attach_app(app)

    r = app.router

    # 1. Stack Config, Discovery & Game Data S3 JSONs
    r.add_route("*", "/gameid_registry/{tail:.*}", handle_gameid_registry)
    r.add_route("*", "/public/server_list", handle_public_server_list)
    r.add_route("*", "/public/server_list/", handle_public_server_list)
    r.add_route("*", "/public/stack_config", handle_stack_config)
    r.add_route("*", "/public/stack_config.json", handle_stack_config)
    r.add_route("*", "/stack_config", handle_stack_config)
    r.add_route("*", "/stack_config.json", handle_stack_config)
    r.add_route("*", "/public/{name}", handle_public_config)
    r.add_route("*", "/twa-game-data{tail:.*}", handle_game_data_file)
    for gfile in (
        "live.versions.json",
        "versions.json",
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
        r.add_route("*", f"/{gfile}", handle_game_data_file)

    # 2. Launcher REST API, Store/Monetization, Webhooks, Admin Panel & Community Mods
    r.add_post("/api/auth/register", handle_api_register)
    r.add_post("/api/auth/login", handle_api_login)
    r.add_get("/api/account/me", handle_api_account_me)
    r.add_get("/api/player/match_prefs", handle_api_match_prefs)
    r.add_post("/api/player/match_prefs", handle_api_match_prefs)
    r.add_post("/api/server/set_active_player", handle_api_set_active_player)
    r.add_post("/api/server/verify_password", handle_api_verify_password)
    r.add_get("/api/server/info", handle_api_server_info)
    r.add_get("/api/server/status", handle_api_server_info)
    r.add_get("/api/mods/manifest", handle_mods_manifest)
    r.add_get("/api/mods/download/{filename}", handle_mod_download)
    r.add_get("/api/mods/client_lua", handle_client_lua_download)
    r.add_get("/shop", handle_web_shop)
    r.add_get("/store", handle_web_shop)
    r.add_get("/admin", handle_web_admin)
    r.add_get("/admin2", handle_admin2_page)
    r.add_get("/admin2/", handle_admin2_page)
    r.add_get("/control", handle_admin2_page)
    r.add_get("/panel", handle_admin2_page)
    r.add_get("/admin2/assets/{filename}", handle_admin2_asset)
    r.add_get("/api/store/catalog", handle_store_catalog)
    r.add_post("/api/promo/redeem", handle_api_promo_redeem)
    r.add_post("/api/webhooks/donate", handle_webhook_donate)
    r.add_post("/api/webhooks/yookassa", handle_webhook_yookassa)
    r.add_route("*", "/api/webhooks/freekassa", handle_webhook_freekassa)
    r.add_get("/api/admin/overview", handle_admin_overview)
    r.add_get("/api/admin/players", handle_admin_players)
    r.add_post("/api/admin/grant", handle_admin_grant)
    r.add_get("/api/admin/promos", handle_admin_promos_list)
    r.add_post("/api/admin/promos", handle_admin_promos_create)
    r.add_delete("/api/admin/promos/{code}", handle_admin_promos_delete)
    r.add_get("/api/admin/donations", handle_admin_donations)
    r.add_get("/api/admin/config", handle_admin_config_get)
    r.add_post("/api/admin/config", handle_admin_config_save)
    # 2b. Master Control Center v2 REST API (`/api/admin2/*`)
    r.add_get("/api/admin2/dashboard", handle_admin2_dashboard)
    r.add_post("/api/admin2/broadcast", handle_admin2_broadcast)
    r.add_get("/api/admin2/players", handle_admin2_players_list)
    r.add_post("/api/admin2/players/create", handle_admin2_player_create)
    r.add_get("/api/admin2/players/{uid}", handle_admin2_player_detail)
    r.add_post("/api/admin2/players/{uid}/update", handle_admin2_player_update)
    r.add_post("/api/admin2/players/{uid}/password", handle_admin2_player_password)
    r.add_post("/api/admin2/players/{uid}/ban", handle_admin2_player_ban)
    r.add_post("/api/admin2/players/{uid}/unban", handle_admin2_player_unban)
    r.add_post("/api/admin2/players/{uid}/kick", handle_admin2_player_kick)
    r.add_delete("/api/admin2/players/{uid}", handle_admin2_player_delete)
    r.add_post("/api/admin2/players/{uid}/commander", handle_admin2_player_commander)
    r.add_post("/api/admin2/players/{uid}/unit", handle_admin2_player_unit)
    r.add_post("/api/admin2/players/{uid}/profile_action", handle_admin2_player_profile_action)
    r.add_get("/api/admin2/economy", handle_admin2_economy_get)
    r.add_post("/api/admin2/economy/save", handle_admin2_economy_save)
    r.add_post("/api/admin2/economy/rebuild_wad", handle_admin2_economy_rebuild)
    r.add_get("/api/admin2/maps", handle_admin2_maps_get)
    r.add_post("/api/admin2/maps", handle_admin2_maps_save)
    r.add_get("/api/admin2/news", handle_admin2_news_list)
    r.add_post("/api/admin2/news", handle_admin2_news_create)
    r.add_delete("/api/admin2/news/{id}", handle_admin2_news_delete)
    r.add_get("/api/admin2/mods", handle_admin2_mods_list)
    r.add_post("/api/admin2/mods/upload", handle_admin2_mods_upload)
    r.add_post("/api/admin2/mods/build", handle_admin2_mods_build)
    r.add_post("/api/admin2/mods/{filename}/meta", handle_admin2_mods_meta)
    r.add_get("/api/admin2/mods/{filename}/inspect", handle_admin2_mods_inspect)
    r.add_delete("/api/admin2/mods/{filename}", handle_admin2_mods_delete)
    r.add_get("/api/admin2/plugins", handle_admin2_plugins_list)
    r.add_get("/api/admin2/plugins/{name}", handle_admin2_plugin_get)
    r.add_post("/api/admin2/plugins/save", handle_admin2_plugin_save)
    r.add_post("/api/admin2/plugins/{name}/toggle", handle_admin2_plugin_toggle)
    r.add_post("/api/admin2/plugins/{name}/reload", handle_admin2_plugin_reload)
    r.add_delete("/api/admin2/plugins/{name}", handle_admin2_plugin_delete)
    r.add_get("/api/admin2/client_lua", handle_admin2_client_lua_get)
    r.add_post("/api/admin2/client_lua", handle_admin2_client_lua_save)
    r.add_get("/api/admin2/logs", handle_admin2_logs)
    r.add_get("/api/admin2/audit", handle_admin2_audit)
    r.add_get("/api/admin2/security/bans", handle_admin2_security_bans)
    r.add_post("/api/admin2/security/unban", handle_admin2_security_unban)
    r.add_get("/api/admin2/maintenance", handle_admin2_maintenance_get)
    r.add_post("/api/admin2/maintenance", handle_admin2_maintenance_save)
    r.add_post("/api/admin2/maintenance/run", handle_admin2_maintenance_run)
    r.add_get("/api/admin2/updates", handle_admin2_updates_get)
    r.add_post("/api/admin2/updates/config", handle_admin2_updates_config)
    r.add_post("/api/admin2/updates/check", handle_admin2_updates_check)
    r.add_post("/api/admin2/updates/apply", handle_admin2_updates_apply)
    r.add_get("/api/admin2/backup/db", handle_admin2_backup_db)
    r.add_route("*", "/api/status", handle_twa_mod_status)
    r.add_route("*", "/v2/rpc/queue_modes", handle_queue_modes_rpc)
    r.add_route("*", "/v2/rpc/{tail:.*}", handle_queue_modes_rpc)
    r.add_route("*", "/healthcheck", handle_healthcheck)

    # 3. Game Client Auth (`CAUSER` / `CASAG` / `CATNC`)
    for auth_p in (
        "/netease/login_netease",
        "/login_netease",
        "/steam/login_steam",
        "/login_steam",
        "/login",
        "/login/",
        "/refresh_xmpp",
        "/refresh_xmpp/",
    ):
        r.add_route("*", auth_p, handle_game_auth)
    r.add_route("*", "/auth/{tail:.*}", handle_game_auth)
    r.add_route("*", "/casag/{tail:.*}", handle_game_auth)
    r.add_route("*", "/causer/{tail:.*}", handle_game_auth)
    r.add_route("*", "/causer", handle_game_auth)
    r.add_route("*", "/neteaseid/{uid}", handle_netease_id_lookup)
    r.add_route("*", "/{bucket}/neteaseid/{uid}", handle_netease_id_lookup)
    r.add_route("*", "/tnc/{tail:.*}", handle_tnc)

    # 4. Profile, Purchase Options (`/event/`), Properties & Friends (`CAPROFILE` / `CARPG`)
    r.add_route("*", "/profile", handle_profile)
    r.add_route("*", "/profile/", handle_profile)
    r.add_route("*", "/profile/{tail:.*}", handle_profile)
    r.add_route("*", "/carpg", handle_profile)
    r.add_route("*", "/carpg/{tail:.*}", handle_profile)
    r.add_route("*", "/event", handle_event_dispatch)
    r.add_route("*", "/event/", handle_event_dispatch)
    r.add_route("*", "/property", handle_property)
    r.add_route("*", "/property/", handle_property)
    r.add_route("*", "/property/{tail:.*}", handle_property)
    r.add_route("*", "/friends/{tail:.*}", handle_friends_action)
    r.add_route("*", "/add_friend", handle_friends_action)
    r.add_route("*", "/remove_friend", handle_friends_action)
    r.add_route("*", "/v3/missions{tail:.*}", handle_missions)
    r.add_route("*", "/v3/check_missions{tail:.*}", handle_missions)
    r.add_route("*", "/v3/cancel_mission{tail:.*}", handle_missions)
    r.add_route("*", "/v3/claim_mission_reward{tail:.*}", handle_missions)
    r.add_route("*", "/v3/reroll_mission{tail:.*}", handle_missions)
    r.add_route("*", "/missions{tail:.*}", handle_missions)
    r.add_route("*", "/tutorial-progress/{tail:.*}", handle_tutorial_progress)
    r.add_route("*", "/news", handle_news)

    # 5. Party & Matchmaking (`CAMM`)
    r.add_route("*", "/create_party", handle_create_party)
    r.add_route("*", "/invite_to_party", handle_invite_to_party)
    r.add_route("*", "/respond_to_party_invitation", handle_respond_party_invite)
    r.add_route("*", "/ready_party", handle_party_ready_toggle)
    r.add_route("*", "/unready_party", handle_party_ready_toggle)
    r.add_route("*", "/remove_player_from_party", handle_party_member_mgmt)
    r.add_route("*", "/leave_party", handle_party_member_mgmt)
    r.add_route("*", "/set_party_leader", handle_party_member_mgmt)
    r.add_route("*", "/change_party_settings", handle_party_member_mgmt)
    r.add_route("*", "/reconnect_to_party", handle_reconnect_to_party)
    r.add_route("*", "/v8/matchmake", handle_matchmake)
    r.add_route("*", "/matchmake", handle_matchmake)
    r.add_route("*", "/matchmake_party", handle_matchmake)
    r.add_route("*", "/cancel", handle_cancel_matchmake)
    r.add_route("*", "/cancel_party_matchmake", handle_cancel_matchmake)
    r.add_route("*", "/force_queue", handle_force_queue)
    r.add_route("*", "/check", handle_check_dispatch)
    r.add_route("*", "/check/", handle_check_dispatch)
    r.add_route("*", "/regions/", handle_regions)
    r.add_route("*", "/set_region/", handle_regions)

    # 6. Custom Battles / Private Lobbies (`CACUGS`)
    r.add_route("*", "/create", handle_cg_create)
    r.add_route("*", "/get_games", handle_cg_get_games)
    r.add_route("*", "/join", handle_cg_join)
    r.add_route("*", "/leave", handle_cg_leave_or_destroy)
    r.add_route("*", "/destroy", handle_cg_leave_or_destroy)
    r.add_route("*", "/change_team", handle_cg_modify)
    r.add_route("*", "/change_squad", handle_cg_modify)
    r.add_route("*", "/change_game_settings", handle_cg_modify)
    r.add_route("*", "/invite", handle_cg_modify)
    r.add_route("*", "/kick_player", handle_cg_modify)
    r.add_route("*", "/ready", handle_cg_modify)
    r.add_route("*", "/unready", handle_cg_modify)
    r.add_route("*", "/start_game", handle_cg_start_game)
    r.add_route("*", "/battle_check", handle_cg_battle_check)
    r.add_route("*", "/get_lobby_room", handle_get_lobby_room)

    # 7. CASA Arbitration & Battle Results
    r.add_route("*", "/enroll", handle_casa_enroll)
    r.add_route("*", "/enroll/", handle_casa_enroll)
    r.add_route("*", "/casa/enroll", handle_casa_enroll)
    r.add_route("*", "/casa/check", handle_casa_check)
    r.add_route("*", "/casa/event", handle_casa_event)
    r.add_route("*", "/battle_results/{tail:.*}", handle_battle_results)
    r.add_route("*", "/battle_results", handle_battle_results)
    r.add_route("*", "/twa-battle-results{tail:.*}", handle_battle_results)

    # 8. Replays, Leaderboards, Promos, S3 Player Settings Blob & Diagnostics
    r.add_route("*", "/replay_header", handle_replay_header)
    r.add_route("*", "/list_replays", handle_list_replays)
    r.add_route("*", "/list_replays/live", handle_list_replays)
    r.add_route("*", "/set_favourite", handle_set_favourite)
    r.add_route("*", "/request_chunk_range", handle_replay_stream_stub)
    r.add_route("*", "/viewer_ping", handle_replay_stream_stub)
    r.add_route("*", "/top_players", handle_top_players)
    r.add_route("*", "/player_percentile", handle_player_percentile)
    r.add_route("*", "/redeem", handle_promo_or_report)
    r.add_route("*", "/redeem-entitlement", handle_promo_or_report)
    r.add_route("*", "/wargaming_offer", handle_promo_or_report)
    r.add_route("*", "/report", handle_promo_or_report)
    r.add_route("*", "/{uid:\\d+}/blob", handle_s3_user_blob)
    r.add_route("*", "/{bucket}/{uid:\\d+}/blob", handle_s3_user_blob)
    r.add_route("*", "/{bucket:user-storage|carpg-replays}/{key:.+}", handle_s3_object)
    r.add_route("*", "/get_upload_link/{tail:.*}", handle_upload_link)
    r.add_route("*", "/dummy_upload{tail:.*}", handle_dummy_upload)
    r.add_route("*", "/{tail:.*}", handle_catch_all)

    return app

"""
Total War: Arena — Unified Cross-Platform Dedicated Server Entrypoint (`server/run_server.py`)

Runs identically on Linux (Ubuntu/Debian/CentOS/Docker), macOS, and Windows!
Starts all 5 real-time multiplayer, voice & monetization services in one asyncio process:
  1. HTTP REST, Game Data S3, Web Store (`/shop`), Admin Panel (`/admin`) & Webhooks (`port 8000`)
  2. Dual XMPP Server (`port 5222`: `twa_notifications` + Friends/Party/MUC Chat)
  3. UDP Region Pinger (`port 55563`)
  4. TCP `CAReconn01` Lockstep Battle Relay (`port 55564`)
  5. UDP Built-in Voice Chat Relay (`port 55565`)
"""

import asyncio
import logging
import logging.handlers
import os
import signal
import sys

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SERVER_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from aiohttp import web
from server.app import create_app
from server.beacon_service import BeaconService
from server.config import CATALOG_META_PATH, detect_lan_ip, load_server_config
from server.relay_server import BattleRelayServer
from server.voice_server import VoiceRelayServer
from server.xmpp_server import DualXmppServer


def _disable_windows_console_quickedit():
    """Prevents accidental mouse clicks inside cmd.exe from freezing server stdout on Windows."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        h = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(h, ctypes.byref(mode)):
            # Clear ENABLE_QUICK_EDIT_MODE (0x0040), keep ENABLE_EXTENDED_FLAGS (0x0080)
            new_mode = (mode.value & ~0x0040) | 0x0080
            kernel32.SetConsoleMode(h, new_mode)
    except Exception:
        pass


_ROTATING_LOG_HANDLER: logging.handlers.RotatingFileHandler | None = None


def apply_log_rotation_settings(maint_cfg: dict | None = None) -> None:
    """Applies `log_max_mb` and `log_backup_count` live to the active RotatingFileHandler."""
    if _ROTATING_LOG_HANDLER is None:
        return
    m = maint_cfg if isinstance(maint_cfg, dict) else (load_server_config().get("maintenance") or {})
    max_mb = max(1, min(500, int(m.get("log_max_mb", 10) or 10)))
    backups = max(0, min(20, int(m.get("log_backup_count", 3) if m.get("log_backup_count") is not None else 3)))
    _ROTATING_LOG_HANDLER.maxBytes = max_mb * 1024 * 1024
    _ROTATING_LOG_HANDLER.backupCount = backups


def setup_logging():
    global _ROTATING_LOG_HANDLER
    _disable_windows_console_quickedit()
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    log_dir = os.environ.get("TWA_LOG_DIR") or SERVER_DIR
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "server.log")
    cfg = load_server_config()
    m = cfg.get("maintenance") or {}
    max_mb = max(1, min(500, int(m.get("log_max_mb", 10) or 10)))
    backups = max(0, min(20, int(m.get("log_backup_count", 3) if m.get("log_backup_count") is not None else 3)))
    fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    _ROTATING_LOG_HANDLER = logging.handlers.RotatingFileHandler(
        log_path,
        mode="a",
        maxBytes=max_mb * 1024 * 1024,
        backupCount=backups,
        encoding="utf-8",
    )
    handlers = [
        logging.StreamHandler(sys.stdout),
        _ROTATING_LOG_HANDLER,
    ]
    logging.basicConfig(level=logging.INFO, format=fmt, handlers=handlers)


async def _maintenance_loop(stop_event: asyncio.Event):
    """Periodic background retention cleanup for sessions, battle_results, replays, audit & ip_bruteforce."""
    from server.db.database import db
    mlog = logging.getLogger("twa.maintenance")
    # Short initial delay so server startup stays instantaneous
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=45.0)
        return
    except asyncio.TimeoutError:
        pass

    while not stop_event.is_set():
        cfg = load_server_config()
        m = cfg.get("maintenance") or {}
        apply_log_rotation_settings(m)
        if m.get("auto_cleanup_enabled", True):
            try:
                rep = await asyncio.to_thread(db.run_maintenance_cleanup, m, vacuum=False)
                if rep.get("total_deleted", 0) > 0:
                    mlog.info(
                        f"[MAINTENANCE] Auto-cleanup removed {rep['total_deleted']} old records: {rep['deleted']}"
                    )
            except Exception as ex:
                mlog.warning(f"[MAINTENANCE] Auto-cleanup error: {ex}")
        interval_min = max(5, min(1440, int(m.get("cleanup_interval_minutes", 60) or 60)))
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_min * 60.0)
            return
        except asyncio.TimeoutError:
            pass


async def _updates_loop(stop_event: asyncio.Event, relay):
    """Periodic GitHub Releases check & optional safe auto-install loop."""
    from server.updater import server_updater, trigger_clean_restart

    ulog = logging.getLogger("twa.updater")
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=30.0)
        return
    except asyncio.TimeoutError:
        pass

    while not stop_event.is_set():
        ucfg = server_updater.get_config()
        if ucfg.get("auto_check_enabled", True):
            try:
                st = await asyncio.to_thread(server_updater.check_latest_sync)
                if st.get("update_available") and st.get("latest"):
                    tag = st["latest"]["tag"]
                    ulog.info(f"[UPDATER] New GitHub release available: {tag} (current: {st['current_version']})")
                    if ucfg.get("auto_install_enabled", False):
                        active_cnt = len(relay.active_battles_list()) if relay else 0
                        if ucfg.get("wait_for_empty_battles", True) and active_cnt > 0:
                            ulog.info(f"[UPDATER] Deferring auto-install of {tag}: {active_cnt} active battle(s) in progress.")
                            try:
                                await asyncio.wait_for(stop_event.wait(), timeout=120.0)
                                return
                            except asyncio.TimeoutError:
                                continue
                        res = await asyncio.to_thread(server_updater.apply_update_sync, tag)
                        if res.get("ok") and res.get("restart_required"):
                            ulog.info(f"[UPDATER] Auto-update to {tag} applied ({res.get('method')}); restarting server...")
                            trigger_clean_restart(delay_sec=1.5)
                            return
                        elif not res.get("ok"):
                            ulog.warning(f"[UPDATER] Auto-install failed: {res.get('message')}")
            except Exception as ex:
                ulog.warning(f"[UPDATER] Check loop error: {ex}")
        interval_min = max(10, min(1440, int(ucfg.get("check_interval_minutes", 60) or 60)))
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_min * 60.0)
            return
        except asyncio.TimeoutError:
            pass


async def run_dedicated_server():
    setup_logging()
    log = logging.getLogger("twa.main")

    if not os.path.exists(CATALOG_META_PATH):
        log.error(f"Missing required game-data file: {CATALOG_META_PATH}")
        sys.exit(1)

    cfg = load_server_config()
    bind_host = str(cfg.get("bind_host", "0.0.0.0"))
    http_port = int(cfg.get("http_port", 8000))
    xmpp_port = int(cfg.get("xmpp_port", 5222))
    udp_port = int(cfg.get("ping_udp_port", 55563))
    relay_port = int(cfg.get("relay_tcp_port", 55564))
    voice_port = int(cfg.get("voice_udp_port", 55565))
    lan_beacon_port = int(cfg.get("lan_beacon_port", 55566))
    tick_ms = int(cfg.get("tick_interval_ms", 100))

    xmpp = DualXmppServer(bind_host=bind_host, port=xmpp_port)
    relay = BattleRelayServer(
        bind_host=bind_host,
        udp_port=udp_port,
        tcp_port=relay_port,
        tick_interval_ms=tick_ms,
    )
    voice = VoiceRelayServer(bind_host=bind_host, udp_port=voice_port)
    beacon = BeaconService(
        bind_host=bind_host,
        http_port=http_port,
        lan_port=lan_beacon_port,
        xmpp_server=xmpp,
    )
    app = create_app(xmpp_server=xmpp, relay_server=relay, voice_server=voice, beacon_service=beacon)

    await xmpp.start()
    await relay.start()
    await voice.start()
    await app["matchmaker"].start()

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, bind_host, http_port)
    await site.start()
    await beacon.start()

    lan_ip = detect_lan_ip()
    pub_cfg = str(cfg.get("public_host", "auto")).strip()
    display_host = lan_ip if pub_cfg.lower() == "auto" else pub_cfg.split(":")[0]
    mcfg = cfg.get("monetization") or {}

    print("=" * 72, flush=True)
    print(f"  {cfg.get('server_name', 'Total War: Arena Dedicated Server')}", flush=True)
    print("=" * 72, flush=True)
    print(f"  Connect Address (Local)  : 127.0.0.1:{http_port}", flush=True)
    print(f"  Connect Address (Public) : {display_host}:{http_port}", flush=True)
    print(f"  Web Store (/shop)        : http://{display_host}:{http_port}/shop", flush=True)
    print(f"  Admin Panel v1 (/admin)  : http://{display_host}:{http_port}/admin", flush=True)
    print(f"  Control Center (/admin2) : http://{display_host}:{http_port}/admin2", flush=True)
    print("  Active Network Services  :", flush=True)
    print(f"    * HTTP API & Game Data : TCP {bind_host}:{http_port}", flush=True)
    print(f"    * Dual XMPP & Chat     : TCP {bind_host}:{xmpp_port}", flush=True)
    print(f"    * Region Ping Echo     : UDP {bind_host}:{relay.udp_port}", flush=True)
    print(f"    * Lockstep Battle Relay: TCP {bind_host}:{relay.tcp_port}", flush=True)
    print(f"    * Built-in Voice Chat  : UDP {bind_host}:{voice.udp_port}", flush=True)
    print(f"    * LAN / Radmin Beacon  : UDP {bind_host}:{beacon.lan_port} ({'ON' if beacon.lan_active else 'OFF'})", flush=True)
    b_en = bool(cfg.get("beacon_enabled", True))
    b_mk = str(cfg.get("beacon_marker") or "twamp-server-beacon-v1")
    pw_st = "PASSWORD PROTECTED (LOCKED)" if str(cfg.get("server_password") or "") else "OPEN (PUBLIC)"
    print(f"    * Internet P2P Beacon  : {'ENABLED' if b_en else 'DISABLED'} (DHT marker: {b_mk})", flush=True)
    print(f"  Server Access Mode       : {pw_st}", flush=True)
    if str(mcfg.get("admin_api_key", "")).startswith("CHANGE_ME"):
        print("  [!] SECURITY NOTICE: Change monetization.admin_api_key & webhook_secret", flush=True)
        print("      in server/server_config.json before exposing to the public internet!", flush=True)
    print("=" * 72, flush=True)
    print("  Press Ctrl+C (or SIGTERM) to stop cleanly.", flush=True)
    print("-" * 72, flush=True)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except (NotImplementedError, RuntimeError):
                pass

    maint_task = asyncio.create_task(_maintenance_loop(stop_event))
    upd_task = asyncio.create_task(_updates_loop(stop_event, relay))
    try:
        await stop_event.wait()
    except asyncio.CancelledError:
        pass
    finally:
        log.info("Shutting down Dedicated Server cleanly...")
        stop_event.set()
        maint_task.cancel()
        upd_task.cancel()
        for tsk in (maint_task, upd_task):
            try:
                await tsk
            except BaseException:
                pass
        await beacon.stop()
        await app["matchmaker"].stop()
        await voice.stop()
        await relay.stop()
        await xmpp.stop()
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(run_dedicated_server())
    except KeyboardInterrupt:
        print("\n[Server] Stopped cleanly.")
    except OSError as oe:
        print(f"\n[ERROR] Не удалось открыть сетевой порт: {oe}", flush=True)
        print("        Возможно, другая копия сервера уже запущена или порт занят другой программой.", flush=True)
        sys.exit(1)
    except Exception as ex:
        import traceback
        traceback.print_exc()
        print(f"\n[ERROR] Критическая ошибка сервера: {ex}", flush=True)
        sys.exit(1)

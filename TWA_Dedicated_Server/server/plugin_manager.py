"""
Total War: Arena — Hot-Reload Server Plugin & Client Lua Script Manager
(`server/plugin_manager.py`)

Provides TWO real, working scripting layers for Total War: Arena private servers:
  1. Server-Side Python Plugins (`server/plugins/*.py`):
     - Hot-load, hot-reload, enable/disable, create/edit/delete from Admin Panel v2!
     - Full exception isolation (a broken plugin logs its traceback & never crashes the server).
     - Real hooks:
         * `on_load(ctx)` / `on_unload(ctx)`
         * `on_player_register(ctx, user_dict)`
         * `on_player_login(ctx, user_dict)`
         * `on_event_after(ctx, user_id, events, result)`
         * `on_battle_reward(ctx, user_id, battle_info, rewards)` -> may return extra rewards dict
         * `on_chat_message(ctx, user_id, username, room_jid, text)` -> may return reply text (str)
  2. Client-Side Frontend Lua Script (`server/mods/client_twa_mod.lua`):
     - Executed inside `Arena.exe`'s real frontend Lua VM (`frontend_scripted.lua`) by `twa_mod.dll`!
     - Served at `GET /api/mods/client_lua` (when enabled) and synced by the Launcher.
"""

import asyncio
import hashlib
import importlib.util
import json
import logging
import os
import re
import time
import traceback
from collections import deque
from types import ModuleType
from typing import Any

from server.config import SERVER_DIR, load_server_config

logger = logging.getLogger("twa.plugins")

PLUGINS_DIR = os.path.join(SERVER_DIR, "plugins")
PLUGINS_STATE_PATH = os.path.join(PLUGINS_DIR, "plugins_state.json")
CLIENT_LUA_PATH = os.path.join(SERVER_DIR, "mods", "client_twa_mod.lua")
_SAFE_PLUGIN_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{1,48}$")


class PluginContext:
    def __init__(self, manager: "PluginManager", plugin_name: str, plugin_config: dict[str, Any]):
        self._mgr = manager
        self.plugin_name = plugin_name
        self.config_data = plugin_config

    @property
    def db(self):
        import server.db.database as db_mod
        return db_mod.db

    @property
    def app(self):
        return self._mgr.app

    def server_config(self) -> dict[str, Any]:
        return load_server_config()

    def log(self, message: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] [{self.plugin_name}] {message}"
        self._mgr._append_log(self.plugin_name, line)
        logger.info(f"[PLUGIN:{self.plugin_name}] {message}")

    def grant(
        self,
        user_id: int,
        gold: int = 0,
        silver: int = 0,
        free_xp: int = 0,
        vip_days: int = 0,
        note: str = "",
    ) -> dict[str, Any]:
        return self.db.grant_player_rewards(
            user_id=int(user_id),
            gold=int(gold),
            silver=int(silver),
            free_xp=int(free_xp),
            vip_days=int(vip_days),
            provider=f"plugin:{self.plugin_name}",
            note=note or f"Награда плагина {self.plugin_name}",
        )

    def broadcast(self, text: str) -> None:
        xmpp = self.app.get("xmpp") if self.app else None
        if xmpp and hasattr(xmpp, "broadcast_system_message"):
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(xmpp.broadcast_system_message(str(text), sender_nick=self.plugin_name.upper()))
            except RuntimeError:
                pass


class LoadedPlugin:
    def __init__(self, name: str, path: str):
        self.name = name
        self.path = path
        self.module: ModuleType | None = None
        self.enabled: bool = False
        self.meta: dict[str, Any] = {
            "name": name,
            "version": "1.0",
            "author": "Server Admin",
            "description": "",
        }
        self.hooks: list[str] = []
        self.last_error: str = ""
        self.loaded_at: int = 0
        self.logs: deque[str] = deque(maxlen=80)


KNOWN_HOOKS = (
    "on_load",
    "on_unload",
    "on_player_register",
    "on_player_login",
    "on_event_after",
    "on_battle_reward",
    "on_chat_message",
)


class PluginManager:
    def __init__(self):
        os.makedirs(PLUGINS_DIR, exist_ok=True)
        self.app: Any = None
        self.plugins: dict[str, LoadedPlugin] = {}
        self.global_logs: deque[str] = deque(maxlen=200)
        self._state: dict[str, dict[str, Any]] = {}
        self._load_state()

    def attach_app(self, app: Any) -> None:
        self.app = app
        self.load_all()

    def _load_state(self) -> None:
        if os.path.exists(PLUGINS_STATE_PATH):
            try:
                with open(PLUGINS_STATE_PATH, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    self._state = raw
                    return
            except Exception:
                pass
        self._state = {
            "chat_commands": {"enabled": True, "config": {}},
            "weekend_double_xp": {"enabled": False, "config": {"multiplier": 2.0}},
            "welcome_gift": {"enabled": False, "config": {"bonus_gold": 250, "bonus_silver": 25000}},
        }
        self._save_state()

    def _save_state(self) -> None:
        os.makedirs(PLUGINS_DIR, exist_ok=True)
        with open(PLUGINS_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(self._state, f, indent=2, ensure_ascii=False)

    def _append_log(self, plugin_name: str, line: str) -> None:
        self.global_logs.append(line)
        lp = self.plugins.get(plugin_name)
        if lp:
            lp.logs.append(line)

    def _discover_plugin_files(self) -> list[tuple[str, str]]:
        os.makedirs(PLUGINS_DIR, exist_ok=True)
        found = []
        for fn in sorted(os.listdir(PLUGINS_DIR)):
            if not fn.endswith(".py") or fn.startswith("_"):
                continue
            name = fn[:-3]
            if _SAFE_PLUGIN_RE.match(name):
                found.append((name, os.path.join(PLUGINS_DIR, fn)))
        return found

    def load_all(self) -> None:
        discovered = dict(self._discover_plugin_files())
        # Unload removed plugins
        for old_name in list(self.plugins.keys()):
            if old_name not in discovered:
                self._unload_single(old_name)
                del self.plugins[old_name]
        # Load/refresh discovered plugins
        for name, path in discovered.items():
            self.reload_plugin(name)

    def _unload_single(self, name: str) -> None:
        lp = self.plugins.get(name)
        if not lp or not lp.module:
            return
        fn = getattr(lp.module, "on_unload", None)
        if callable(fn):
            try:
                ctx = PluginContext(self, name, self._state.get(name, {}).get("config", {}))
                fn(ctx)
            except Exception as ex:
                lp.last_error = f"on_unload error: {ex}"
        lp.module = None
        lp.hooks = []

    def reload_plugin(self, name: str) -> dict[str, Any]:
        if not _SAFE_PLUGIN_RE.match(name):
            raise ValueError(f"Недопустимое имя плагина: {name}")
        path = os.path.join(PLUGINS_DIR, f"{name}.py")
        if not os.path.isfile(path):
            raise FileNotFoundError(f"Файл плагина не найден: {name}.py")

        lp = self.plugins.get(name)
        if lp is None:
            lp = LoadedPlugin(name, path)
            self.plugins[name] = lp
        else:
            self._unload_single(name)

        st = self._state.setdefault(name, {"enabled": False, "config": {}})
        lp.enabled = bool(st.get("enabled", False))
        lp.last_error = ""

        # Parse metadata even when disabled, and load module fully when enabled
        try:
            spec = importlib.util.spec_from_file_location(f"twa_user_plugin_{name}", path)
            if spec is None or spec.loader is None:
                raise RuntimeError("Не удалось создать spec для модуля")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            raw_meta = getattr(mod, "PLUGIN_META", None)
            if isinstance(raw_meta, dict):
                lp.meta = {
                    "name": str(raw_meta.get("name") or name),
                    "version": str(raw_meta.get("version") or "1.0"),
                    "author": str(raw_meta.get("author") or "Server Admin"),
                    "description": str(raw_meta.get("description") or ""),
                }
            lp.hooks = [h for h in KNOWN_HOOKS if callable(getattr(mod, h, None))]
            if lp.enabled:
                lp.module = mod
                lp.loaded_at = int(time.time())
                on_load = getattr(mod, "on_load", None)
                if callable(on_load):
                    ctx = PluginContext(self, name, st.get("config", {}))
                    on_load(ctx)
                self._append_log(name, f"[{time.strftime('%H:%M:%S')}] [{name}] Плагин загружен (hooks: {', '.join(lp.hooks) or 'none'})")
            else:
                lp.module = None
        except Exception:
            tb = traceback.format_exc()
            lp.last_error = tb
            lp.module = None
            self._append_log(name, f"[{time.strftime('%H:%M:%S')}] [{name}] ERROR: {tb.splitlines()[-1]}")
            logger.error(f"[PLUGIN:{name}] Failed to load:\n{tb}")

        return self._serialize_plugin(lp)

    def _serialize_plugin(self, lp: LoadedPlugin) -> dict[str, Any]:
        st = self._state.get(lp.name, {})
        return {
            "id": lp.name,
            "filename": f"{lp.name}.py",
            "enabled": lp.enabled,
            "active": lp.enabled and lp.module is not None,
            "meta": lp.meta,
            "hooks": lp.hooks,
            "config": st.get("config", {}),
            "last_error": lp.last_error,
            "loaded_at": lp.loaded_at,
            "logs": list(lp.logs)[-25:],
        }

    def list_plugins(self) -> list[dict[str, Any]]:
        # Ensure any newly dropped files are visible
        for name, _ in self._discover_plugin_files():
            if name not in self.plugins:
                self.reload_plugin(name)
        return [self._serialize_plugin(self.plugins[k]) for k in sorted(self.plugins.keys())]

    def get_plugin_code(self, name: str) -> dict[str, Any]:
        if not _SAFE_PLUGIN_RE.match(name):
            raise ValueError("Недопустимое имя плагина.")
        path = os.path.join(PLUGINS_DIR, f"{name}.py")
        if not os.path.isfile(path):
            raise FileNotFoundError(f"Плагин '{name}' не найден.")
        with open(path, "r", encoding="utf-8") as f:
            code = f.read()
        lp = self.plugins.get(name)
        info = self._serialize_plugin(lp) if lp else {"id": name, "enabled": False, "meta": {"name": name}}
        return {**info, "code": code}

    def save_plugin_code(
        self,
        name: str,
        code: str,
        enabled: bool | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean = str(name or "").strip().replace(".py", "")
        if not _SAFE_PLUGIN_RE.match(clean):
            raise ValueError("Имя плагина: только латиница, цифры и '_' (2..49 символов, начинается с буквы).")
        # Syntax-check before saving so syntax errors are caught immediately
        compile(code, f"{clean}.py", "exec")
        os.makedirs(PLUGINS_DIR, exist_ok=True)
        path = os.path.join(PLUGINS_DIR, f"{clean}.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write(code)
        st = self._state.setdefault(clean, {"enabled": False, "config": {}})
        if enabled is not None:
            st["enabled"] = bool(enabled)
        if isinstance(config, dict):
            st["config"] = config
        self._save_state()
        return self.reload_plugin(clean)

    def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        if not _SAFE_PLUGIN_RE.match(name):
            raise ValueError("Недопустимое имя плагина.")
        st = self._state.setdefault(name, {"enabled": False, "config": {}})
        st["enabled"] = bool(enabled)
        self._save_state()
        return self.reload_plugin(name)

    def delete_plugin(self, name: str) -> bool:
        if not _SAFE_PLUGIN_RE.match(name):
            raise ValueError("Недопустимое имя плагина.")
        self._unload_single(name)
        self.plugins.pop(name, None)
        self._state.pop(name, None)
        self._save_state()
        path = os.path.join(PLUGINS_DIR, f"{name}.py")
        if os.path.isfile(path):
            os.remove(path)
            return True
        return False

    # ------------------------------------------------------------------
    # Runtime Hook Dispatchers (100% Exception-Safe!)
    # ------------------------------------------------------------------
    def emit_sync(self, hook: str, *args, **kwargs) -> None:
        for name, lp in list(self.plugins.items()):
            if not (lp.enabled and lp.module):
                continue
            fn = getattr(lp.module, hook, None)
            if not callable(fn):
                continue
            try:
                ctx = PluginContext(self, name, self._state.get(name, {}).get("config", {}))
                fn(ctx, *args, **kwargs)
            except Exception:
                tb = traceback.format_exc()
                lp.last_error = tb
                self._append_log(name, f"[{time.strftime('%H:%M:%S')}] [{name}] {hook} ERROR: {tb.splitlines()[-1]}")

    def emit_battle_reward(
        self,
        user_id: int,
        battle_info: dict[str, Any],
        rewards: dict[str, Any],
    ) -> dict[str, int]:
        """Allows plugins to grant extra post-battle rewards (e.g. Weekend 2x XP/Silver!)."""
        extra_total = {"gold": 0, "silver": 0, "free_xp": 0, "vip_days": 0}
        for name, lp in list(self.plugins.items()):
            if not (lp.enabled and lp.module):
                continue
            fn = getattr(lp.module, "on_battle_reward", None)
            if not callable(fn):
                continue
            try:
                ctx = PluginContext(self, name, self._state.get(name, {}).get("config", {}))
                res = fn(ctx, user_id, battle_info, dict(rewards))
                if isinstance(res, dict):
                    for k in extra_total:
                        extra_total[k] += int(res.get(k) or 0)
            except Exception:
                tb = traceback.format_exc()
                lp.last_error = tb
                self._append_log(name, f"[{time.strftime('%H:%M:%S')}] [{name}] on_battle_reward ERROR: {tb.splitlines()[-1]}")
        return extra_total

    async def emit_chat_message(
        self,
        user_id: str,
        username: str,
        room_jid: str,
        text: str,
    ) -> list[str]:
        """Dispatches chat messages to plugins; collects optional system reply strings."""
        replies: list[str] = []
        for name, lp in list(self.plugins.items()):
            if not (lp.enabled and lp.module):
                continue
            fn = getattr(lp.module, "on_chat_message", None)
            if not callable(fn):
                continue
            try:
                ctx = PluginContext(self, name, self._state.get(name, {}).get("config", {}))
                res = fn(ctx, user_id, username, room_jid, text)
                if asyncio.iscoroutine(res):
                    res = await res
                if isinstance(res, str) and res.strip():
                    replies.append(res.strip())
            except Exception:
                tb = traceback.format_exc()
                lp.last_error = tb
                self._append_log(name, f"[{time.strftime('%H:%M:%S')}] [{name}] on_chat_message ERROR: {tb.splitlines()[-1]}")
        return replies

    # ------------------------------------------------------------------
    # Client Frontend Lua Script (`twa_mod.lua`) Management
    # ------------------------------------------------------------------
    def get_client_lua(self) -> dict[str, Any]:
        cfg = load_server_config()
        enabled = bool(cfg.get("client_lua_enabled", False))
        code = ""
        source = "custom"
        if os.path.isfile(CLIENT_LUA_PATH):
            with open(CLIENT_LUA_PATH, "r", encoding="utf-8", errors="replace") as f:
                code = f.read()
        else:
            source = "default"
            # Read default template from launcher patch if nearby, else minimal template
            cand = os.path.join(os.path.dirname(os.path.dirname(SERVER_DIR)), "TWA_Launcher", "client_patch", "twa_mod.lua")
            if os.path.isfile(cand):
                with open(cand, "r", encoding="utf-8", errors="replace") as f:
                    code = f.read()
            else:
                code = (
                    "-- Custom Frontend Lua Script (loaded by twa_mod.dll inside Arena.exe)\n"
                    "-- Available globals: m_root, UIComponent, twa_status(), twa_log(text)\n"
                    "function twa_tick()\n"
                    "  -- Your custom UI script logic here\n"
                    "end\n"
                )
        sha = hashlib.sha256(code.encode("utf-8")).hexdigest() if code else ""
        return {
            "enabled": enabled,
            "source": source,
            "sha256": sha,
            "size": len(code.encode("utf-8")),
            "code": code,
        }

    def save_client_lua(self, code: str, enabled: bool | None = None) -> dict[str, Any]:
        os.makedirs(os.path.dirname(CLIENT_LUA_PATH), exist_ok=True)
        with open(CLIENT_LUA_PATH, "w", encoding="utf-8") as f:
            f.write(code)
        if enabled is not None:
            from server.config import SERVER_CONFIG_PATH
            cfg = load_server_config()
            cfg["client_lua_enabled"] = bool(enabled)
            with open(SERVER_CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
        return self.get_client_lua()


plugin_manager = PluginManager()

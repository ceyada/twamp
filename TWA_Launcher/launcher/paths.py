"""
Runtime Path & Persistent User Configuration Helpers (`launcher/paths.py`)

Works identically when run from Python source (`python launcher/launcher_gui.py`)
AND when frozen into standalone Windows executables (`TWA_Launcher.exe` / `TWA_Installer.exe`)
via PyInstaller (`sys._MEIPASS`).
"""

import ctypes
import json
import os
import sys
from typing import Any


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_resource_root() -> str:
    """Folder containing bundled `client_patch/` and `assets/`."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return str(sys._MEIPASS)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_app_dir() -> str:
    """Directory where the running `.exe` (or `TWA_Launcher` folder) resides."""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_patch_dir() -> str:
    cand = os.path.join(get_resource_root(), "client_patch")
    if os.path.isdir(cand):
        return cand
    return os.path.join(get_app_dir(), "client_patch")


def get_icon_path() -> str:
    for root in (get_resource_root(), get_app_dir()):
        p = os.path.join(root, "assets", "twa_icon.ico")
        if os.path.isfile(p):
            return p
    return ""


def get_user_config_dir() -> str:
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(appdata, "TWA_OpenLauncher")
    os.makedirs(path, exist_ok=True)
    return path


def enable_high_dpi():
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def apply_dark_titlebar(root) -> None:
    """Enables Windows 10/11 native dark title bar (`DWMWA_USE_IMMERSIVE_DARK_MODE`) so the window chrome matches our obsidian UI."""
    if sys.platform != "win32":
        return
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        val = ctypes.c_int(1)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def _json_load(path: str, default: Any) -> Any:
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def _json_save(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def load_launcher_config() -> dict[str, Any]:
    path = os.path.join(get_user_config_dir(), "config.json")
    cfg: dict[str, Any] = {
        "game_dir": "",
        "last_server": "127.0.0.1:8000",
        "language": "ru",
        "game_language": "ru",
        "auto_refresh_sec": 20,
        "beacon_marker": "twamp-server-beacon-v1",
    }
    loaded = _json_load(path, {})
    if isinstance(loaded, dict):
        cfg.update(loaded)
    if cfg.get("language") not in ("ru", "en"):
        cfg["language"] = "ru"
    if cfg.get("game_language") not in ("ru", "en"):
        cfg["game_language"] = "ru"
    try:
        ar = int(cfg.get("auto_refresh_sec", 20))
        cfg["auto_refresh_sec"] = ar if ar in (0, 10, 15, 20, 30, 60) else 20
    except Exception:
        cfg["auto_refresh_sec"] = 20
    return cfg


def save_launcher_config(cfg: dict[str, Any]) -> None:
    path = os.path.join(get_user_config_dir(), "config.json")
    _json_save(path, cfg)


def load_servers() -> list[dict[str, Any]]:
    path = os.path.join(get_user_config_dir(), "servers.json")
    default_list = [
        {"name": "Локальный сервер (Этот ПК)", "ip": "127.0.0.1", "port": 8000},
    ]
    data = _json_load(path, None)
    if isinstance(data, list) and data:
        return data
    return default_list


def save_servers(servers: list[dict[str, Any]]) -> None:
    path = os.path.join(get_user_config_dir(), "servers.json")
    _json_save(path, servers)


def load_sessions() -> dict[str, dict[str, Any]]:
    path = os.path.join(get_user_config_dir(), "sessions.json")
    data = _json_load(path, {})
    return data if isinstance(data, dict) else {}


def save_sessions(sessions: dict[str, dict[str, Any]]) -> None:
    path = os.path.join(get_user_config_dir(), "sessions.json")
    _json_save(path, sessions)


def load_server_passwords() -> dict[str, str]:
    path = os.path.join(get_user_config_dir(), "server_passwords.json")
    data = _json_load(path, {})
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def save_server_passwords(pw_map: dict[str, str]) -> None:
    path = os.path.join(get_user_config_dir(), "server_passwords.json")
    _json_save(path, pw_map)


def load_server_history() -> list[dict[str, Any]]:
    path = os.path.join(get_user_config_dir(), "server_history.json")
    data = _json_load(path, [])
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict) and item.get("ip"):
            try:
                out.append(
                    {
                        "name": str(item.get("name") or item["ip"]),
                        "ip": str(item["ip"]).strip(),
                        "port": int(item.get("port", 8000)),
                        "last_connected": int(item.get("last_connected", 0)),
                    }
                )
            except Exception:
                continue
    return out


def save_server_history(history: list[dict[str, Any]]) -> None:
    path = os.path.join(get_user_config_dir(), "server_history.json")
    _json_save(path, history[:100])

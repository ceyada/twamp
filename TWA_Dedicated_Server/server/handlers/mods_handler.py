"""
Open-Source SA-MP-Style Server Mod, PFH4/PFH5 Pack Inspector/Builder & Client Lua Handler
(`server/handlers/mods_handler.py`)

Features:
  - Lists `.pack` mods in `server/mods/` with SHA-256 caching, enable/disable, required/version/description metadata
  - `GET /api/mods/manifest` -> returns enabled mods + optional custom client `twa_mod.lua` manifest
  - `GET /api/mods/download/{filename}` -> streams `.pack` mod files to Launcher
  - `GET /api/mods/client_lua` -> serves server-customized frontend `twa_mod.lua` (when enabled)
  - `inspect_pack_file(path)` -> parses both plain & encrypted PFH4/PFH5 `.pack` archives cleanly
  - `build_pfh5_mod_pack(filename, files)` -> builds a valid PFH5 Mod (`type=3`) `.pack` right from Admin Panel v2!
"""

import hashlib
import json
import os
import re
import struct
import time
from typing import Any
from aiohttp import web

from server.config import SERVER_DIR, load_server_config

_SHA_CACHE: dict[str, tuple[int, int, str]] = {}
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9_\-\.]+\.pack$")
PFH5_KEY = b"#:AhppdV-!PEfz&}[]Nv?6w4guU%dF5.fq:n*-qGuhBJJBm&?2tPy!geW/+k#pG?"


def get_mods_dir() -> str:
    cfg = load_server_config()
    rel = str(cfg.get("mods_dir") or "mods")
    path = rel if os.path.isabs(rel) else os.path.join(SERVER_DIR, rel)
    os.makedirs(path, exist_ok=True)
    return path


def _manifest_meta_path() -> str:
    return os.path.join(get_mods_dir(), "mods_manifest.json")


def load_mods_meta() -> dict[str, dict[str, Any]]:
    meta_file = _manifest_meta_path()
    if not os.path.exists(meta_file):
        return {}
    try:
        with open(meta_file, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
        if isinstance(raw, list):
            return {str(item["filename"]): dict(item) for item in raw if isinstance(item, dict) and item.get("filename")}
    except Exception:
        pass
    return {}


def save_mods_meta(meta: dict[str, dict[str, Any]]) -> None:
    os.makedirs(get_mods_dir(), exist_ok=True)
    with open(_manifest_meta_path(), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)


def _file_sha256(path: str) -> tuple[int, str]:
    st = os.stat(path)
    sz = int(st.st_size)
    mt = int(st.st_mtime)
    cached = _SHA_CACHE.get(path)
    if cached and cached[0] == sz and cached[1] == mt:
        return sz, cached[2]
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    digest = h.hexdigest()
    _SHA_CACHE[path] = (sz, mt, digest)
    return sz, digest


def _peek_pack_type(path: str) -> str:
    try:
        with open(path, "rb") as f:
            hdr = f.read(8)
        if len(hdr) >= 8 and hdr[:4] in (b"PFH4", b"PFH5"):
            flags = struct.unpack_from("<I", hdr, 4)[0]
            return {0: "boot", 1: "release", 2: "patch", 3: "mod", 4: "movie"}.get(flags & 0x0F, "unknown")
    except OSError:
        pass
    return "unknown"


def list_server_mods(include_disabled: bool = False) -> list[dict[str, Any]]:
    cfg = load_server_config()
    if not include_disabled and not cfg.get("mods_enabled", True):
        return []

    mdir = get_mods_dir()
    meta_overrides = load_mods_meta()

    mods: list[dict[str, Any]] = []
    for fname in sorted(os.listdir(mdir)):
        if not _SAFE_FILENAME_RE.match(fname):
            continue
        full = os.path.join(mdir, fname)
        if not os.path.isfile(full):
            continue
        ov = meta_overrides.get(fname, {})
        enabled = bool(ov.get("enabled", True))
        if not include_disabled and not enabled:
            continue
        sz, sha = _file_sha256(full)
        mods.append(
            {
                "filename": fname,
                "size": sz,
                "sha256": sha,
                "pack_type": _peek_pack_type(full),
                "enabled": enabled,
                "required": bool(ov.get("required", True)),
                "description": str(ov.get("description", f"Server mod package: {fname}")),
                "version": str(ov.get("version", "1.0")),
                "updated_at": int(os.path.getmtime(full)),
                "download_url": f"/api/mods/download/{fname}",
            }
        )
    return mods


def inspect_pack_file(path: str, max_entries: int = 500) -> dict[str, Any]:
    """Parses PFH4 & PFH5 (both standard mod packs & encrypted Arena packs) to list contained files."""
    if not os.path.isfile(path):
        raise FileNotFoundError("Файл .pack не найден.")
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 28:
        raise ValueError("Файл слишком мал для формата PFH4/PFH5.")

    magic = data[:4].decode("ascii", errors="replace")
    if magic not in ("PFH4", "PFH5"):
        raise ValueError(f"Неподдерживаемая сигнатура pack-файла: {magic!r} (ожидается PFH4 или PFH5).")

    flags, pack_idx_cnt, pack_idx_len, file_cnt, file_idx_len, timestamp = struct.unpack_from("<6I", data, 4)
    pack_type = flags & 0x0F
    has_ext_hdr = bool(flags & 0x40)
    is_encrypted = bool(flags & 0x80)
    has_timestamps = bool(flags & 0x10)
    has_arena_ext = bool(flags & 0x100)
    type_names = {0: "boot", 1: "release", 2: "patch", 3: "mod", 4: "movie"}

    # Exact header sizes verified from game.dll table at 0x11381c5c:
    # PFH4 = 0x1C (28B), PFH5 = 0x20 (32B), plus +0x10 (16B) when flags & 0x100!
    if magic == "PFH5":
        hdr_size = 0x20 + (0x10 if has_arena_ext else 0)
    else:
        hdr_size = 0x1C + (0x14 if has_ext_hdr else 0)
    pos = hdr_size + pack_idx_len
    entries: list[dict[str, Any]] = []

    if is_encrypted:
        rem = file_cnt
        for idx in range(file_cnt):
            if pos + 4 > len(data):
                break
            rem -= 1
            r = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            sz = ((~rem) & 0xFFFFFFFF) ^ r ^ 0xE10B73F4
            m = (~sz) & 0xFF
            ch = bytearray()
            i = 0
            while pos < len(data):
                c = data[pos] ^ m ^ PFH5_KEY[i % 64]
                pos += 1
                if c == 0:
                    break
                ch.append(c)
                i += 1
            if idx < max_entries:
                entries.append({"path": ch.decode("utf-8", errors="replace"), "size": int(sz)})
    else:
        # Arena PFH4 & PFH5 unencrypted entries have NO compression byte: [uint32 size][opt uint32 ts][path\0]
        for idx in range(file_cnt):
            if pos + 4 > len(data):
                break
            sz = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            if has_timestamps:
                pos += 4
            end = data.find(b"\x00", pos)
            if end == -1:
                break
            name = data[pos:end].decode("utf-8", errors="replace")
            pos = end + 1
            if idx < max_entries:
                entries.append({"path": name, "size": int(sz)})

    return {
        "filename": os.path.basename(path),
        "size": len(data),
        "magic": magic,
        "pack_type": type_names.get(pack_type, str(pack_type)),
        "encrypted": is_encrypted,
        "total_files": int(file_cnt),
        "timestamp": int(timestamp),
        "truncated": file_cnt > max_entries,
        "files": entries,
    }


def build_pfh5_mod_pack(
    filename: str,
    files: list[tuple[str, bytes]],
    description: str = "",
    version: str = "1.0",
    required: bool = True,
) -> dict[str, Any]:
    """
    Builds a valid standard unencrypted PFH5 Mod `.pack` (`type=3`, `flags=3`) directly in `server/mods/`
    and updates `mods_manifest.json` so players auto-download and mount it via `User.script.txt`!
    """
    clean_name = re.sub(r"[^A-Za-z0-9_\-\.]", "_", str(filename or "").strip())
    if not clean_name.lower().endswith(".pack"):
        clean_name += ".pack"
    if not _SAFE_FILENAME_RE.match(clean_name):
        raise ValueError("Недопустимое имя файла .pack (используйте латиницу, цифры, '-', '_').")
    if not files:
        raise ValueError("Добавьте хотя бы один файл внутрь .pack мода.")

    index_buf = bytearray()
    data_buf = bytearray()
    clean_files: list[tuple[str, bytes]] = []
    for raw_path, payload in files:
        p_norm = str(raw_path or "").strip().lstrip("/\\").replace("/", "\\")
        if not p_norm or ".." in p_norm:
            raise ValueError(f"Недопустимый внутренний путь файла: {raw_path!r}")
        raw_b = payload if isinstance(payload, (bytes, bytearray)) else str(payload).encode("utf-8")
        clean_files.append((p_norm, bytes(raw_b)))

    for p_norm, raw_b in clean_files:
        # Arena PFH5 plain entry: uint32 size + null-terminated path (no compression byte)
        index_buf += struct.pack("<I", len(raw_b))
        index_buf += p_norm.encode("utf-8") + b"\x00"
        data_buf += raw_b

    # Arena PFH5 header (0x20 = 32 bytes): magic(4), flags(3=mod), pack_idx_cnt(0), pack_idx_len(0), file_cnt, file_idx_len, timestamp, extra(0)
    hdr = b"PFH5" + struct.pack("<7I", 3, 0, 0, len(clean_files), len(index_buf), int(time.time()), 0)
    mdir = get_mods_dir()
    out_path = os.path.join(mdir, clean_name)
    with open(out_path, "wb") as f:
        f.write(hdr)
        f.write(index_buf)
        f.write(data_buf)
    _SHA_CACHE.pop(out_path, None)

    meta = load_mods_meta()
    meta[clean_name] = {
        "enabled": True,
        "required": bool(required),
        "description": str(description or f"Custom server mod ({len(clean_files)} files)"),
        "version": str(version or "1.0"),
    }
    save_mods_meta(meta)
    sz, sha = _file_sha256(out_path)
    return {
        "filename": clean_name,
        "size": sz,
        "sha256": sha,
        "files_count": len(clean_files),
        "description": meta[clean_name]["description"],
        "version": meta[clean_name]["version"],
    }


def save_uploaded_mod(
    filename: str,
    raw_bytes: bytes,
    description: str = "",
    version: str = "1.0",
    required: bool = True,
) -> dict[str, Any]:
    clean_name = re.sub(r"[^A-Za-z0-9_\-\.]", "_", os.path.basename(str(filename or "").strip()))
    if not clean_name.lower().endswith(".pack"):
        raise ValueError("Разрешена загрузка только файлов с расширением .pack")
    if not _SAFE_FILENAME_RE.match(clean_name):
        raise ValueError("Недопустимое имя .pack файла.")
    if len(raw_bytes) < 28 or raw_bytes[:4] not in (b"PFH4", b"PFH5"):
        raise ValueError("Файл не является корректным Total War PFH4/PFH5 .pack архивом.")

    mdir = get_mods_dir()
    out_path = os.path.join(mdir, clean_name)
    with open(out_path, "wb") as f:
        f.write(raw_bytes)
    _SHA_CACHE.pop(out_path, None)

    meta = load_mods_meta()
    cur = meta.get(clean_name, {})
    meta[clean_name] = {
        "enabled": bool(cur.get("enabled", True)),
        "required": bool(required),
        "description": str(description or cur.get("description") or f"Server mod package: {clean_name}"),
        "version": str(version or cur.get("version") or "1.0"),
    }
    save_mods_meta(meta)
    sz, sha = _file_sha256(out_path)
    return {"filename": clean_name, "size": sz, "sha256": sha, **meta[clean_name]}


def update_mod_meta(filename: str, updates: dict[str, Any]) -> dict[str, Any]:
    if not _SAFE_FILENAME_RE.match(filename):
        raise ValueError("Недопустимое имя файла.")
    full = os.path.join(get_mods_dir(), filename)
    if not os.path.isfile(full):
        raise FileNotFoundError(f"Мод '{filename}' не найден.")
    meta = load_mods_meta()
    cur = meta.get(filename, {"enabled": True, "required": True, "version": "1.0", "description": f"Server mod package: {filename}"})
    for k in ("enabled", "required"):
        if k in updates:
            cur[k] = bool(updates[k])
    for k in ("description", "version"):
        if k in updates and updates[k] is not None:
            cur[k] = str(updates[k])
    meta[filename] = cur
    save_mods_meta(meta)
    sz, sha = _file_sha256(full)
    return {"filename": filename, "size": sz, "sha256": sha, **cur}


def delete_mod(filename: str) -> bool:
    if not _SAFE_FILENAME_RE.match(filename):
        raise ValueError("Недопустимое имя файла.")
    mdir = get_mods_dir()
    full = os.path.realpath(os.path.join(mdir, filename))
    if not full.startswith(os.path.realpath(mdir) + os.sep):
        raise ValueError("Недопустимый путь.")
    removed = False
    if os.path.isfile(full):
        os.remove(full)
        _SHA_CACHE.pop(full, None)
        removed = True
    meta = load_mods_meta()
    if filename in meta:
        meta.pop(filename, None)
        save_mods_meta(meta)
    return removed


async def handle_mods_manifest(request: web.Request) -> web.Response:
    cfg = load_server_config()
    mods = list_server_mods(include_disabled=False)
    from server.plugin_manager import plugin_manager
    clua = plugin_manager.get_client_lua()
    return web.json_response(
        {
            "status": "ok",
            "server_name": cfg.get("server_name", "Total War: Arena — Open Dedicated Server"),
            "mods_enabled": bool(cfg.get("mods_enabled", True)),
            "count": len(mods),
            "mods": mods,
            "client_lua": {
                "enabled": clua["enabled"],
                "sha256": clua["sha256"] if clua["enabled"] else "",
                "size": clua["size"] if clua["enabled"] else 0,
                "download_url": "/api/mods/client_lua",
            },
        }
    )


async def handle_mod_download(request: web.Request) -> web.Response:
    fname = str(request.match_info.get("filename") or "")
    if not _SAFE_FILENAME_RE.match(fname) or "/" in fname or "\\" in fname or ".." in fname:
        return web.json_response({"status": "error", "message": "Invalid mod filename"}, status=400)

    mdir = get_mods_dir()
    full = os.path.realpath(os.path.join(mdir, fname))
    if not full.startswith(os.path.realpath(mdir) + os.sep) or not os.path.isfile(full):
        return web.json_response({"status": "error", "message": "Mod not found"}, status=404)

    return web.FileResponse(
        path=full,
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "Cache-Control": "public, max-age=3600",
        },
    )


async def handle_client_lua_download(request: web.Request) -> web.Response:
    from server.plugin_manager import plugin_manager
    clua = plugin_manager.get_client_lua()
    if not clua["enabled"]:
        return web.json_response({"status": "disabled", "message": "Custom client Lua is disabled"}, status=404)
    return web.Response(text=clua["code"], content_type="text/plain", charset="utf-8")

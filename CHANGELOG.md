# Changelog

## v1.0.0 — Initial Public Release

### Open Dedicated Server (`TWA_Dedicated_Server`)
- **Full 5-service cross-platform backend** (Linux, Docker, Windows, macOS) in a single Python `asyncio` process (~40–50 MB RAM idle):
  - HTTP REST API, Game Data S3, Web Store (`/shop`), Admin v1 (`/admin`), Master Control Center v2 (`/admin2`) — TCP `8000`
  - Dual XMPP server (`twa_notifications` + Friends / Party / MUC Chat) — TCP `5222`
  - UDP Region Ping Echo — UDP `55563`
  - TCP `CAReconn01` Lockstep Battle Relay — TCP `55564`
  - UDP Built-in Voice Chat Relay — UDP `55565`
- **Authentic Game Mechanics & Progression**:
  - Complete Tier I–X economy (`server/economy_config.json`) with authentic prices for units, equipment, consumables, commander tiers, cosmetics, and XP conversion (`25 Unit XP + 1 Gold -> 25 Free XP`).
  - All 6 factions, all 25 commanders, 317 units, squad equip/replace, permanent 3D backgrounds, unit dyes, portraits, daily missions, replays, leaderboards, PvP (with smart bot backfill), Co-op vs AI, and Private Custom Lobbies.
- **Bilingual RU / EN Web Interfaces** (Russian default, instant `RU | EN` toggle + `?lang=en` support):
  - **Master Control Center v2 (`/admin2`, `/control`, `/panel`)** — 9-section zero-CDN Pro panel: Dashboard & Telemetry, Accounts & Moderation (ban/unban, kick, delete, password reset, create account, deep Player Inspector), Hot-Reload Tier I–X Economy Studio (without `wad.pack`), Shop/VIP/Promos, `.pack` Mod Studio + PFH4/PFH5 Inspector & Builder, Maps & News, Hot-Reload Python Plugin IDE (`chat_commands`, `weekend_double_xp`, `welcome_gift`), Client Lua (`twa_mod.lua`) publisher, Live Logs, Audit Trail, and Online SQLite DB Backup.
  - **Classic Admin Panel (`/admin`)** and **Player Web Store (`/shop`)**.
- **Complete Bilingual Documentation**: Full Russian and English guides covering Configuration, Monetization/Webhooks, Mods & Plugins, Architecture/API, and Linux/Docker/Nginx deployment.

### Open Launcher & Installer (`TWA_Launcher`)
- **Standalone Windows Executables**: `TWA_Launcher.exe` and `TWA_Installer.exe` (PyInstaller builds with full Python & C++ source included).
- **Live Server Auto-Refresh**: Manual `Refresh` button plus configurable automatic periodic refresh (`Off / 10s / 15s / 20s / 30s / 60s`, default `20s`) with live timestamp.
- **Full RU / EN Localization**: Language choice right in `TWA_Installer.exe` (Russian default) and instant `RU | EN` switcher in `TWA_Launcher.exe`.
- **In-Game Russian Localization & Language Switcher**:
  - Unlocked unsigned community `.pack` mod loading in `game.dll` (1-byte signature check bypass in `game_dll_patch.json` with automatic upgrade for already-patched clients).
  - Bundled open-source Russian UI localization overlay pack (`client_patch/twa_loc_ru.pack`, 2,621 translated keys across 42 `.loc` tables, zero original English bloat, built via `tools/build_ru_loc_pack.py` + `tools/ru_dictionary.json`).
  - Clean 1-click **Russian (RU) ↔ English (EN)** game language switcher in Launcher & Installer without altering `local_en.pack`, plus 1-click import for external community `local_ru.pack` archives.
- **Zero NetEase Dependency**: Original open-source C++ `online_platform_netease.Release.dll` replacement + safe SHA-256 `game.dll` patcher with automatic `.orig.bak` backup & restore.

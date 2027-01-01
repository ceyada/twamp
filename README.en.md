# Total War: Arena — Open Dedicated Server & Launcher

> **Language:** [🇷🇺 Русский](README.md) | **🇬🇧 English**

A fully open-source, cross-platform dedicated server platform and multiplayer launcher for **Total War: Arena** (built in the open SA-MP community spirit): anyone can host their own server on Windows, Linux VPS, or Docker, customize Tier I–X economy, monetization, `.pack` mods, and Python plugins, while players join any server by IP or domain through one open launcher.

> **Legal Disclaimer**  
> This repository contains **only original open-source code** for the dedicated server, launcher, installer, C++ platform replacement DLL, community Russian UI localization dictionary/pack, configuration templates, and documentation.  
> It contains **zero** copyrighted Total War: Arena game binaries or assets (`Arena.exe`, `game.dll`, vanilla `*.pack`, etc.). Players must provide their own copy of the Total War: Arena game client.

---

## What's New (Recent Releases)

> Full release history: **[CHANGELOG.md](CHANGELOG.md)**

- **`v1.7.5`** — **Consecutive-match spawn-screen OOM crash guard** (runtime `apply_d3d_oom_recovery_guard()` in `online_platform_netease.Release.dll`), **restored & live-calibrated Classic TAB scoreboard** (`battle_points_config`), **16th map (`Passage of Augustus`) Z-order fix** (`twa_mod.lua` v1.7.5 adopts all checkboxes directly into `twa_map_panel` + hides overlapping tooltip), and **rotating 60-mission Daily Missions pool with real reroll** (`missions_catalog.py`; live-verified in `Arena.exe` + **15/15** self-checks).
- **`v1.7.4`** — **1-Click Auto-Migration from Third-Party Launchers (incl. Ad-Arma)** with zero copyrighted game files (auto-discovers vanilla `game.dll.*` backups + compact ~8 KB SHA-256-verified `foreign_game_dll_reverts.json` revert manifest, restores `wad.pack.revival`/`*.pack.orig`, and quarantines `ad_arma.pack` & proxy DLLs into `_other_launcher_backup/`; 4 E2E migration tests + **15/15** self-checks).
- **`v1.7.3`** — **Fixed post-battle Hangar mode checkboxes vanishing & Maps button floating unresponsive (`twa_mod.lua` v1.7.3)** (prevented `box:SetDisabled(nil)` from poisoning `game.dll`'s `LuaWrapper->valid` flag at `0x102DED90`, enforced strict typing across all `UIComponent` calls, and verified live across 3D battle → Hangar → map submenu click + **15/15** self-checks).
- **`v1.7.2`** — **Fixed Windows `TWA_Launcher.exe` GitHub self-update & relaunch** (removed conflicting `CREATE_NO_WINDOW | DETACHED_PROCESS` flags, waits for PyInstaller `--onefile` parent bootloader + 50-attempt retry with `.old` rename fallback, strips `_PYI_*`/`_MEI*`/`TCL_LIBRARY` on relaunch, and auto-requests UAC in protected folders like `Program Files`; live frozen `.exe` E2E verified + **15/15** self-checks).
- **`v1.7.1`** — **Fixed `game.dll+0x182741` crash when claiming Daily Missions (`button_claim`)** (runtime `IsComponentType` NULL-guard in `online_platform_netease.Release.dll`), fixed post-battle `twa_mod.lua` v1.7.1 widget reuse, and enhanced `/v3/claim_mission_reward` with live reward popup events (**15/15** self-checks + live `Arena.exe` verification).
- **`v1.7.0`** — **Complete Spanish (`ES`) localization** for the entire game (**`twa_loc_es.pack`**, `21,790` keys across 90 `.loc` tables), Launcher, Installer, in-game `twa_mod.lua` v1.7 overlay, and `/admin2`, `/shop`, `/admin` web panels (`RU | EN | ES`), plus **GitHub Releases Auto-Updater with checkboxes** for both **Server** (`/admin2 -> System & Backups`, battle-safe restart, preserves DB/configs/mods) and **Launcher** (PE-verified atomic Windows self-swap & relaunch) (**15/15** self-checks).
- **`v1.6.0`** — **Native in-game 16-map checkbox filter submenu** next to PLAY (`All (16)` / `New (4)` / any subset), **smart multi-player intersection matchmaking** (`modes ∩ maps`), and matching multi-map checkbox filter in `TWA_Launcher.exe` (**14/14** self-checks).
- **`v1.5.0`** — **In-game, Launcher & Chat (`/mode`, `/map`, `/maps`) Battle Mode & Map Selector**, unlocked **4 hidden maps** (**Oasis, Changban, Vesuvius, Mycale** — **16 battlefields × 2 modes = 32 presets**), **Classic 1-life mode now works with AI bots** (runtime fix for `game.dll+0x4254df`), plus **bulletproof per-server mod isolation** via `data/_twa_mod_cache/` (**13/13** self-checks).
- **`v1.4.0`** — Moved battle results from RAM to disk-backed SQLite (`battle_results`), added live-configurable `RotatingFileHandler` for `server.log`, scheduled retention auto-cleanup, and Storage & Maintenance controls (+ `VACUUM`) in `/admin2 -> System & Backups` (**12/12** self-checks).
- **`v1.3.1`** — Seamless mid-battle `CAReconn01` TCP reconnect (`35s` grace window, 1 MiB TX replay buffer, exact `server_rx`, half-open socket handoff) + Admin v2 SQLite integer overflow clamp.
- **`v1.3.0`** — **Complete 100% open-source Russian localization** (`twa_loc_ru.pack`: `22,772` translated keys across `90` `.loc` tables, `0` markup errors).
- **`v1.2.0`** — **82% server RAM reduction** (`286 MB -> ~36–52 MB` live on Linux VPS), `TCP_NODELAY` battle relay, progressive IP anti-bruteforce (`5m -> 15m -> 1h -> 24h`), and **🕘 Server History** tab in Launcher.
- **`v1.1.0 / v1.1.1`** — Zero-cost decentralized P2P server beacon (BitTorrent Mainline DHT + LAN UDP `55566`) and password-protected servers (`🔒` / `🔓`).

---

## Repository Layout

| Directory | Purpose |
|---|---|
| [`TWA_Dedicated_Server/`](TWA_Dedicated_Server/) | Cross-platform Dedicated Server (Python `asyncio` + SQLite), bilingual RU/EN Web Store (`/shop`), Classic Admin (`/admin`), **Master Control Center v2 (`/admin2`)**, `.pack` Mod Studio, Python Plugin Engine, Docker/Linux/Windows installers, and docs. |
| [`TWA_Launcher/`](TWA_Launcher/) | Open Windows Launcher & Installer (`TWA_Launcher.exe`, `TWA_Installer.exe` + full Python & C++ source), auto game finder, safe SHA-256 client patcher with backup, periodic server list auto-refresh, bilingual RU/EN UI, built-in Russian game localization pack & language switcher, and automatic server mod sync. |

---

## Key Features

### Dedicated Server (`TWA_Dedicated_Server`)
- **All 6 multiplayer & discovery services in one lightweight process (~40–50 MB RAM idle — runs even on a 1 vCPU / 300 MB free RAM Linux VPS):**
  - `TCP 8000` — HTTP REST API, Game Data S3, `/shop`, `/admin`, `/admin2`, payment webhooks.
  - `TCP 5222` — Dual XMPP (`twa_notifications` + Friends, Party, Private & MUC Chat).
  - `UDP 55563` — Region Ping Echo.
  - `TCP 55564` — Lockstep Battle Relay (`CAReconn01`).
  - `UDP 55565` — Built-in UDP Voice Chat Relay.
  - `UDP 55566` + **Global P2P DHT Beacon** — 100% free, zero-server automatic discovery via BitTorrent Mainline DHT (BEP-5) worldwide + instant LAN / Radmin VPN broadcast discovery.
- **Password-Protected Private Servers (`🔒 Locked` / `🔓 Open`):** Optional `server_password` (via `server_config.json`, `TWA_SERVER_PASSWORD`, or `/admin2`) enforced server-side on registration, login, and game launch.
- **Authentic Game Mechanics & Progression:**
  - Authentic Tier I–X economy (`server/economy_config.json`) covering units, equipment, consumables, commander tiers, abilities, dyes, 3D backgrounds, portraits, and XP conversion (`25 Unit XP + 1 Gold -> 25 Free XP`).
  - All 6 factions, all 25 commanders, 317 units, PvP Matchmaking (with smart bot backfill), Co-op vs AI, Private Custom Lobbies, replays, daily missions, and leaderboards.
- **Master Control Center v2 (`/admin2`) — Bilingual RU / EN:**
  - **Accounts & Moderation:** Permanent/temporary bans with reason, live kick, account deletion, password reset, account creation, deep Player Inspector (resources `+/-` & `=`, VIP, Player Level 1–500, stats/MMR, all commanders & units, profile heal/reset).
  - **Live Hot-Reload Economy:** Adjust Tier I–X pricing & global multiplier directly in the browser **without restarting and without `wad.pack`** on any OS.
  - **Store & Monetization:** Manage VIP packages, bundles, conversion rates, `/shop` donation items, promo codes, HMAC-SHA256 webhooks, YooKassa, and FreeKassa.
  - **Mods & Plugins:** Upload `.pack` mods (up to 256 MB), inspect PFH4/PFH5 archives, build custom `.pack` mods in-browser, edit hot-reload Python server plugins (`chat_commands`, `weekend_double_xp`, `welcome_gift`), and optionally publish client `twa_mod.lua`.
  - **Logs, Audit & Backups:** Live `server.log` viewer, admin audit log, raw JSON editor, and online SQLite backup (`arena.db`).

### Open Launcher & Installer (`TWA_Launcher`)
- **Bilingual RU / EN Interface:** Choose Russian (default) or English during installation and switch anytime in the Launcher header.
- **SA-MP-Style Server Browser & Auto-Refresh:** Sub-tabs for **★ Favorites | 🌐 Internet (Beacon) | 📡 Local Network (LAN) | 🕘 History** (with live Online/Offline status and Clear History), Access column (`🔓 Open` / `🔒 Locked`) with masked password prompts, manual Refresh button, and configurable periodic auto-refresh (`Off / 10s–60s`, default `20s`).
- **In-Game Language Switcher (RU / EN):** Built-in open-source Russian UI localization mod (`twa_loc_ru.pack`, 22,772 keys across 90 `.loc` tables) plus 1-click import for external community `local_ru.pack` files — toggle between Russian and original English cleanly without modifying `local_en.pack`.
- **Zero NetEase Dependency & Unlocked Community Modding:** Replaces NetEase SDK with open-source C++ `online_platform_netease.Release.dll`, enables built-in voice chat & friends/chat, and unlocks unsigned community `.pack` mod loading in `game.dll` (with automatic `.orig.bak` vanilla backup).

---

## Quick Start

### 1. Run Your Dedicated Server

#### Windows
```bat
cd TWA_Dedicated_Server
deploy\install_windows.bat
Start_Server.bat
```
On first launch, `server/server_config.json` is created automatically from `server/server_config.example.json` along with an isolated `.venv`.

#### Linux VPS (Ubuntu / Debian / CentOS — automated `systemd` setup)
```bash
cd TWA_Dedicated_Server
chmod +x deploy/install_linux.sh start_server.sh
sudo ./deploy/install_linux.sh
```

#### Docker Compose
```bash
cd TWA_Dedicated_Server/deploy
cp .env.example .env
# Set strong TWA_ADMIN_KEY and TWA_WEBHOOK_SECRET in .env
docker compose up -d --build
```

Web interfaces (all include a `RU | EN` toggle in the header):
- Master Control Center v2: `http://<SERVER_IP>:8000/admin2`
- Classic Admin v1: `http://<SERVER_IP>:8000/admin`
- Player Web Store: `http://<SERVER_IP>:8000/shop`
- Healthcheck: `http://<SERVER_IP>:8000/healthcheck`

### 2. Connect as a Player (Windows)
1. Run `TWA_Launcher/TWA_Installer.exe`, pick your language (**Русский** or **English**) and game language, let it auto-detect your Total War: Arena folder, and click **Install & Configure**.
2. Open `TWA_Launcher/TWA_Launcher.exe`.
3. Select a server (or click **+ Add Server** and enter `IP:Port`), register/sign in on the **Account & VIP** tab, and click **▶ PLAY**.

---

## Automated Server Self-Checks (10/10)

```bash
cd TWA_Dedicated_Server
python server/tests/test_server_selfcheck.py
```

---

## Documentation

| Topic | Russian | English |
|---|---|---|
| Server Overview | [TWA_Dedicated_Server/README.md](TWA_Dedicated_Server/README.md) | [TWA_Dedicated_Server/README.en.md](TWA_Dedicated_Server/README.en.md) |
| Configuration & `/admin2` | [CONFIGURATION.md](TWA_Dedicated_Server/docs/CONFIGURATION.md) | [docs/en/CONFIGURATION.md](TWA_Dedicated_Server/docs/en/CONFIGURATION.md) |
| Monetization & Donations | [MONETIZATION_AND_DONATIONS.md](TWA_Dedicated_Server/docs/MONETIZATION_AND_DONATIONS.md) | [docs/en/MONETIZATION_AND_DONATIONS.md](TWA_Dedicated_Server/docs/en/MONETIZATION_AND_DONATIONS.md) |
| Mods, `.pack` Builder & Plugins | [MODS_GUIDE.md](TWA_Dedicated_Server/docs/MODS_GUIDE.md) | [docs/en/MODS_GUIDE.md](TWA_Dedicated_Server/docs/en/MODS_GUIDE.md) |
| Architecture & REST/XMPP API | [ARCHITECTURE_AND_API.md](TWA_Dedicated_Server/docs/ARCHITECTURE_AND_API.md) | [docs/en/ARCHITECTURE_AND_API.md](TWA_Dedicated_Server/docs/en/ARCHITECTURE_AND_API.md) |
| Linux, Docker & Nginx Deploy | [DEPLOY_LINUX_AND_DOCKER.md](TWA_Dedicated_Server/docs/DEPLOY_LINUX_AND_DOCKER.md) | [docs/en/DEPLOY_LINUX_AND_DOCKER.md](TWA_Dedicated_Server/docs/en/DEPLOY_LINUX_AND_DOCKER.md) |
| Player Guide (Launcher) | [README_PLAYERS.md](TWA_Launcher/README_PLAYERS.md) | [README_PLAYERS.en.md](TWA_Launcher/README_PLAYERS.en.md) |

---

## License

Released under the **MIT License** — see [LICENSE](LICENSE).

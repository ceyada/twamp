# Total War: Arena — Open Dedicated Server

> **Language:** [🇷🇺 Русский](README.md) | **🇬🇧 English**

Standalone, cross-platform (Linux / Docker / Windows / macOS) dedicated server for **Total War: Arena** with zero copyrighted game assets, built-in Web Store (`/shop`), Classic Admin (`/admin`), **Master Control Center v2 (`/admin2`)**, `.pack` Mod Studio, Python Plugin Engine, and full multiplayer + voice support.

---

## Network Ports & Services

All 5 real-time services run inside a single Python `asyncio` process (`server/run_server.py`), consuming only **~40–50 MB RAM** at idle:

| Service | Protocol & Port | Purpose |
|---|---|---|
| HTTP REST, S3 Game Data, Web UI | `TCP 8000` | Auth, Profile/Events, Matchmaking, Custom Battles, `/shop`, `/admin`, `/admin2`, Webhooks, Mod downloads |
| Dual XMPP Server | `TCP 5222` | `twa_notifications` real-time profile sync + Friends, Party, Private & MUC Chat |
| Region Ping Echo | `UDP 55563` | In-game ping measurement |
| Lockstep Battle Relay | `TCP 55564` | `CAReconn01` multiplayer battle synchronization |
| Built-in Voice Chat Relay | `UDP 55565` | Party & Battle voice channels (NetEase-free) |
| LAN / Radmin UDP Beacon | `UDP 55566` | Instant local / VPN server discovery (`TWAMP_DISCOVER_V1`) |
| Global P2P Internet Beacon | `UDP` (ephemeral) | Zero-cost automatic discovery on BitTorrent Mainline DHT (BEP-5) |

---

## Quick Start

### Windows
```bat
deploy\install_windows.bat
Start_Server.bat
```

### Linux (Ubuntu / Debian / CentOS — `systemd` service)
```bash
chmod +x deploy/install_linux.sh start_server.sh
sudo ./deploy/install_linux.sh
```

### Docker Compose
```bash
cd deploy
cp .env.example .env
# Edit TWA_ADMIN_KEY and TWA_WEBHOOK_SECRET inside .env
docker compose up -d --build
```

> **First-Run Config Bootstrap:** If `server/server_config.json` does not exist yet (e.g. after `git clone`), the server automatically copies `server/server_config.example.json` to `server/server_config.json`. Always replace `CHANGE_ME_*` secrets before exposing your server to the public internet!

---

## Web Interfaces (Bilingual RU / EN)

Every web UI defaults to Russian and includes a **`RU | EN`** toggle in the top bar (also honors `?lang=en`):

- **Master Control Center v2:** `http://<HOST>:8000/admin2` (aliases: `/control`, `/panel`)
  - Live telemetry, online players, active battles/lobbies, and XMPP broadcasts.
  - Deep Player Inspector: ban/temp-ban/unban, kick, delete, password reset, create account, `+/-` and `=` resources, VIP controls, Player Level `1–500`, stats/MMR, all 25 commanders & 317 units, profile heal/reset.
  - Hot-reload Tier I–X Economy Studio (`economy_config.json` overlay — works without `wad.pack`!).
  - Shop, VIP packages, bundles, conversion rates, donation products & promo codes.
  - `.pack` Mod Upload (up to 256 MB), PFH4/PFH5 Pack Inspector, in-browser Mod Builder, Battle Maps Pool, and In-Game News.
  - Hot-reload Python Plugin IDE (`server/plugins/`) and Client Lua (`twa_mod.lua`) publisher.
  - Live `server.log` viewer, admin audit trail, expert JSON editor, and online SQLite `arena.db` backup.
- **Classic Admin Panel v1:** `http://<HOST>:8000/admin`
- **Player Web Store & Promo Redeemer:** `http://<HOST>:8000/shop`

---

## Self-Check Suite (10/10)

Verify the entire server stack on an isolated temporary database:
```bash
python server/tests/test_server_selfcheck.py
```

---

## Documentation (English)

- [Configuration & Economy](docs/en/CONFIGURATION.md)
- [Monetization, Web Store & Webhooks](docs/en/MONETIZATION_AND_DONATIONS.md)
- [Mods, Pack Builder, Python Plugins & Client Lua](docs/en/MODS_GUIDE.md)
- [Architecture & REST / XMPP / Relay API](docs/en/ARCHITECTURE_AND_API.md)
- [Linux VPS, Docker & Nginx Deployment](docs/en/DEPLOY_LINUX_AND_DOCKER.md)

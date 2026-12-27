# Architecture & Network API Reference

> **Language:** [🇷🇺 Русский](../ARCHITECTURE_AND_API.md) | **🇬🇧 English**

---

## 1. High-Level Architecture

`server/run_server.py` starts **5 asynchronous services** inside one lightweight Python `asyncio` process (~40–50 MB RAM idle):

```
┌─────────────────────────────────────────────────────────────────────────┐
│                    TWA Dedicated Server (asyncio)                       │
├──────────────────────┬───────────────────────┬──────────────────────────┤
│ HTTP REST & Web UI   │ Dual XMPP (TCP 5222)  │ Battle & Voice Relays    │
│ (TCP 8000, aiohttp)  │                       │                          │
│ • Game Auth & Config │ • twa_notifications   │ • UDP 55563 Ping Echo    │
│ • Profile & Events   │   (profile deltas)    │ • TCP 55564 CAReconn01   │
│ • Matchmaking & PvE  │ • Social / Friends    │   Lockstep Battle Relay  │
│ • Custom Battles     │ • Party & MUC Chat    │ • UDP 55565 Voice Relay  │
│ • S3 Game Data JSONs │ • Plugin Chat Hooks   │   (Party & Battle voice) │
│ • /shop, /admin      │                       │                          │
│ • /admin2 (Pro v2)   │                       │                          │
└──────────┬───────────┴───────────┬───────────┴────────────┬─────────────┘
           └───────────────────────┴────────────────────────┘
                                   ▼
                 SQLite (`server/data/arena.db`) +
        Runtime Hot-Overlay (`shop_runtime.py`) + Plugins (`server/plugins/`)
```

---

## 2. Public & Launcher REST Endpoints

| Method & Path | Purpose |
|---|---|
| `GET /healthcheck` | Healthcheck (`200 OK` JSON) |
| `GET /api/server/info` | Live server metadata for Launcher browser (name, MOTD, online count, battles, VIP rate, active mods, ports) |
| `POST /api/auth/register` | Register a new player account (`username`, `password`) |
| `POST /api/auth/login` | Sign in & receive `session_token` (enforces ban checks) |
| `GET /api/account/me` | Current balances, VIP status & onboarding state (`X-Session-Token`) |
| `POST /api/server/set_active_player` | Binds active session token before launching `Arena.exe` |
| `GET /api/mods/manifest` | Enabled `.pack` mods (with SHA-256) + optional `client_lua` manifest |
| `GET /api/mods/download/{filename}` | Streams `.pack` mod binary |
| `GET /api/mods/client_lua` | Serves custom `twa_mod.lua` when published |
| `GET /shop`, `GET /api/store/catalog` | Bilingual RU/EN Web Store & JSON catalog |
| `POST /api/promo/redeem` | Redeem promo code (`X-Session-Token` or `username`+`password`) |
| `POST /api/webhooks/donate` | Universal HMAC-SHA256 payment webhook |
| `POST /api/webhooks/yookassa` | YooKassa payment webhook |
| `POST /api/webhooks/freekassa` | FreeKassa SCI MD5 webhook |

---

## 3. Master Control Center v2 API (`/api/admin2/*`)

All `/api/admin2/*` endpoints require `X-Admin-Key: <monetization.admin_api_key>` (or `Authorization: Bearer <key>`).

### Telemetry & Broadcast
- `GET /api/admin2/dashboard` — live KPIs, online players, active battles, custom lobbies, system RAM/uptime/DB size.
- `POST /api/admin2/broadcast` — send XMPP announcement to all online players (optionally publish to `/news`).

### Accounts & Moderation
- `GET /api/admin2/players?q=&filter=all|online|vip|banned|staff` — search & filter accounts.
- `POST /api/admin2/players/create` — create account with custom role & starting resources.
- `GET /api/admin2/players/{uid}` — full player inspector (balances, VIP, level, stats, 25 commanders, 317 units, history).
- `POST /api/admin2/players/{uid}/update` — edit display name, role, notes, exact (`=`) or delta (`+/-`) resources, VIP, player level (`1–500`), stats/MMR.
- `POST /api/admin2/players/{uid}/ban` / `unban` / `kick` / `password` / `profile` (`heal` | `reset`).
- `POST /api/admin2/players/{uid}/commander` — grant/update commander tier (`1–10`), talent points, XP.
- `POST /api/admin2/players/{uid}/unit` — `grant`, `revoke`, `set_xp`, `grant_faction`, `grant_all`.
- `DELETE /api/admin2/players/{uid}` — permanently delete account.

### Economy, Shop, Maps & News
- `GET /api/admin2/economy` / `POST /api/admin2/economy` — read/hot-save `economy_config.json` + starter/battle rewards.
- `POST /api/admin2/economy/rebuild` — rebuild base JSONs from local `wad.pack` (optional).
- `GET /api/admin2/maps` / `POST /api/admin2/maps` — hot-update battle maps pool (`maps.json`).
- `GET /api/admin2/news` / `POST /api/admin2/news` / `DELETE /api/admin2/news/{id}` — manage in-game `/news`.

### Mods, Plugins, Config, Logs & Backups
- `GET /api/admin2/mods` / `POST /api/admin2/mods/upload` / `POST /api/admin2/mods/build` / `GET /api/admin2/mods/{file}/inspect` / `POST /api/admin2/mods/{file}/meta` / `DELETE /api/admin2/mods/{file}`.
- `GET /api/admin2/plugins` / `POST /api/admin2/plugins/save` / `POST /api/admin2/plugins/{id}/toggle` / `POST /api/admin2/plugins/{id}/reload` / `DELETE /api/admin2/plugins/{id}`.
- `GET /api/admin2/client_lua` / `POST /api/admin2/client_lua`.
- `GET /api/admin2/logs` / `GET /api/admin2/audit` / `GET /api/admin2/backup/db`.

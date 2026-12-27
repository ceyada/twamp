# Configuration & Server Economy

> **Language:** [🇷🇺 Русский](../CONFIGURATION.md) | **🇬🇧 English**

All server parameters can be configured either visually inside the **Master Control Center v2 (`/admin2`)** (with instant hot-reload) or by editing JSON files and environment variables directly.

---

## 1. Main Server Config (`server/server_config.json`)

On a fresh GitHub clone, `server/server_config.json` is excluded from Git so secrets are never leaked. On first run, the server automatically copies [`server/server_config.example.json`](../../server/server_config.example.json) -> `server/server_config.json`.

Key sections:
- **Identity & Network:** `server_name`, `motd`, `region`, `bind_host` (`0.0.0.0`), `public_host` (`auto` auto-detects LAN/VPN/VPS IP from client `Host` header, or set a fixed public IP/domain), `http_port` (`8000`), `xmpp_port` (`5222`), `ping_udp_port` (`55563`), `relay_tcp_port` (`55564`), `voice_udp_port` (`55565`).
- **Matchmaking & Lockstep:** `tick_interval_ms` (`100`), `pvp_team_size` (`10`), `pvp_min_humans_timeout_sec` (`12` — fills remaining slots with AI bots after timeout), `pve_team_size` (`10`).
- **Starter Economy & Battle Rewards:**
  - `starter_economy`: `silver_cents`, `gold_cents`, `free_xp_cents` (note: in-game values × `100`, e.g. `25000000` = `250,000` Silver), `vip_days`.
  - `vip_reward_multiplier`: `1.5` (+50% Silver & XP with active VIP).
  - `battle_rewards`: Win/Loss rewards for Silver, Unit XP, Commander XP, and Free XP (in `*_cents`).
- **Mods, Beacon & Access Control:** `mods_enabled` (`true`), `mods_dir` (`"mods"`), `client_lua_enabled` (`false`), `server_password` (`""` = public/open; non-empty = password-protected `🔒` server), `beacon_enabled` (`true` = auto-announce on global BitTorrent Mainline DHT), `beacon_marker` (`"twamp-server-beacon-v1"`), `lan_beacon_port` (`55566`).
- **Monetization & Admin Security:**
  - `monetization.admin_panel_enabled` (`true`)
  - `monetization.admin_api_key` — **MUST** be changed from `CHANGE_ME_*` before public deployment!
  - `monetization.webhook_secret` — HMAC-SHA256 secret for payment webhooks.
  - `monetization.external_checkout_url`, `store_currency`, `freekassa_merchant_id`, `freekassa_secret2`.

### Environment Variable Overrides (Docker / `systemd`)

| Variable | Overrides |
|---|---|
| `TWA_SERVER_NAME` | `server_name` |
| `TWA_MOTD` | `motd` |
| `TWA_REGION` | `region` |
| `TWA_BIND_HOST` | `bind_host` |
| `TWA_PUBLIC_HOST` | `public_host` |
| `TWA_HTTP_PORT`, `TWA_XMPP_PORT`, `TWA_UDP_PORT`, `TWA_RELAY_PORT`, `TWA_VOICE_PORT`, `TWA_LAN_BEACON_PORT` | Network ports |
| `TWA_SERVER_PASSWORD` | `server_password` (blank = open server) |
| `TWA_BEACON_ENABLED`, `TWA_BEACON_MARKER` | `beacon_enabled`, `beacon_marker` |
| `TWA_ADMIN_KEY` | `monetization.admin_api_key` |
| `TWA_WEBHOOK_SECRET` | `monetization.webhook_secret` |
| `TWA_CHECKOUT_URL` | `monetization.external_checkout_url` |
| `TWA_STORE_CURRENCY` | `monetization.store_currency` |
| `TWA_DB_PATH`, `TWA_CONFIG_PATH`, `TWA_LOG_DIR` | File/directory locations |

---

## 2. Tier I–X Economy Studio (`server/economy_config.json`)

`server/economy_config.json` controls authentic Tier I–X prices (in regular displayed game units; the server converts to `*_cents` automatically):
- `price_multiplier` (`1.0` = authentic, `0.5` = 50% discount event, `2.0` = hardcore)
- `unit_unlock_xp_by_tier`, `unit_silver_cost_by_tier`, `unit_replenish_full_silver_by_tier`, `premium_unit_replenish_factor`
- `equipment_xp_by_tier`, `equipment_silver_by_tier`, `equipment_col_multipliers`
- `commander_tier_xp_by_tier`
- `consumable_silver_by_tier`, `consumable_gold_by_tier`, `default_paid_skin_gold`

### Instant Hot-Reload (No `wad.pack` Needed!)
Saving changes in `/admin2` -> **Tier I–X Economy** applies a live runtime overlay via `server/shop_runtime.py` on **any OS** (Linux VPS, Docker, Windows) without requiring `wad.pack` or restarting the server. Connected clients pick up updated prices on their next login.

---

## 3. Shop & Showcase Config (`server/shop_config.json`)

Controls:
- `vip_packages` (`SHOP -> PREMIUM TIME`)
- `shop_bundles` (`SHOP -> BUNDLES`)
- `conversion_rates`: `silver_per_1_gold` (default `500`) and `free_xp_per_1_gold` (default `25`, automatically synchronized to the in-game XP conversion purchase option!)
- `featured_showcase`: `promotion_commander`, `featured_commanders`, `top_seller_commanders`
- `donation_products`: cards displayed in `/shop` (supports optional `title_en`, `description_en`, `badge_en` fields for English visitors!)

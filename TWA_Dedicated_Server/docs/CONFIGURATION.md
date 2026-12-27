# Настройка сервера (`server_config.json`, `shop_config.json` и `economy_config.json`)

Все настройки сервера вынесены в три прозрачных JSON-файла в папке `server/`. Любой из них можно редактировать вручную **или визуально прямо в браузере через Control Center v2 (`/admin2`)** — изменения экономики, магазина и пула карт применяются **мгновенно на лету без перезапуска сервера**!

> При чистом клонировании с GitHub шаблон `server/server_config.example.json` автоматически копируется в `server/server_config.json` скриптами `deploy/init_keys.py`, `deploy/install_linux.sh` и `deploy/install_windows.bat` с генерацией криптостойких ключей.

---

## 1. Основной конфиг — `server/server_config.json`

```json
{
  "server_name": "Total War: Arena — Open Dedicated Server",
  "motd": "Welcome Commanders! PvP, Co-op vs AI, Private Lobbies, Shop/VIP & Community Mods enabled.",
  "region": "global",
  "bind_host": "0.0.0.0",
  "public_host": "auto",
  "http_port": 8000,
  "xmpp_port": 5222,
  "ping_udp_port": 55563,
  "relay_tcp_port": 55564,
  "voice_udp_port": 55565,
  "tick_interval_ms": 100,
  "pvp_team_size": 10,
  "pvp_min_humans_timeout_sec": 12,
  "pve_team_size": 10,
  "starter_economy": {
    "silver_cents": 25000000,
    "gold_cents": 2500000,
    "free_xp_cents": 5000000,
    "vip_days": 7
  },
  "vip_reward_multiplier": 1.5,
  "battle_rewards": {
    "win_silver_cents": 150000,
    "loss_silver_cents": 85000,
    "win_unit_xp_cents": 45000,
    "loss_unit_xp_cents": 25000,
    "win_commander_xp_cents": 35000,
    "loss_commander_xp_cents": 20000,
    "win_free_xp_cents": 12000,
    "loss_free_xp_cents": 6000
  },
  "mods_enabled": true,
  "mods_dir": "mods",
  "client_lua_enabled": false,
  "server_password": "",
  "beacon_enabled": true,
  "beacon_marker": "twamp-server-beacon-v1",
  "lan_beacon_port": 55566,
  "maps_pool": {
    "disabled_maps": [],
    "default_map": "rubicon_territory"
  },
  "monetization": {
    "admin_panel_enabled": true,
    "admin_api_key": "CHANGE_ME_ADMIN_SECRET_KEY",
    "webhook_secret": "CHANGE_ME_WEBHOOK_HMAC_SECRET",
    "freekassa_merchant_id": "",
    "freekassa_secret2": "",
    "external_checkout_url": "",
    "store_currency": "RUB"
  }
}
```

### Важная единица измерения: `*_cents`
В `server_config.json` (в отличие от визуального интерфейса `/admin2`, который пересчитывает автоматически) валюты и опыт хранятся в сотых долях (`×100`):
- `100` `gold_cents` = **1 Золото** (`2500000` = **25 000 Золота**).
- `100` `silver_cents` = **1 Серебро** (`25000000` = **250 000 Серебра**).
- `100` `free_xp_cents` = **1 Свободный опыт** (`5000000` = **50 000 Free XP**).

### Ключевые параметры

| Параметр | Описание |
|----------|----------|
| `server_name` / `motd` | Название сервера в лаунчере, `/shop`, `/admin2` и приветственное сообщение. |
| `public_host` | `"auto"` (рекомендуется) подставляет IP/домен из заголовка `Host` (одновременно работает для `127.0.0.1`, LAN, Radmin VPN и белого IP). |
| `http_port` / `xmpp_port` / `ping_udp_port` / `relay_tcp_port` / `voice_udp_port` | Порты пяти сервисов (`8000`, `5222`, `55563`, `55564`, `55565`). |
| `pvp_min_humans_timeout_sec` | Время ожидания живых игроков в PvP до добора ботами (по умолчанию `12` сек). |
| `vip_reward_multiplier` | Множитель наград за бой для VIP-аккаунтов (`1.5` = +50%, `2.0` = x2). |
| `mods_enabled` / `mods_dir` | Включение раздачи `.pack` модов из папки `server/mods/`. |
| `client_lua_enabled` | Публикация кастомного клиентского UI-скрипта `server/mods/client_twa_mod.lua` игрокам через лаунчер. |
| `server_password` | Опциональный пароль входа на сервер (пусто = открытый сервер `🔓`, непусто = закрытый `🔒`, проверяется на сервере при регистрации, входе и запуске игры; также `TWA_SERVER_PASSWORD`). |
| `beacon_enabled` / `beacon_marker` / `lan_beacon_port` | Бесплатный автоматический P2P DHT-маяк (BitTorrent Mainline DHT BEP-5, без центрального сервера) + локальный UDP-маяк (`55566`) для мгновенного обнаружения серверов в лаунчере на вкладках «Интернет (Маяк)» и «LAN». |
| `maps_pool` | Список отключённых карт (`disabled_maps`) и карта по умолчанию для Приватного лобби (`default_map`) — применяется на лету к `maps.json`. |

---

## 2. Магазин, VIP и витрина — `server/shop_config.json`

Все значения в `shop_config.json` указываются в **обычных единицах** (без умножения на 100) и редактируются визуально в **`/admin2` → «Магазин, VIP, Промо»**:

1. **`vip_packages`** — пакеты на вкладке `SHOP → PREMIUM TIME`.
2. **`shop_bundles`** — наборы на вкладке `SHOP → BUNDLES` (`gold_cost`, `vip_days`, `silver`, `free_xp`, `loc_key`).
3. **`conversion_rates`** — курсы обмена:
   ```json
   "conversion_rates": {
     "silver_per_1_gold": 500,
     "free_xp_per_1_gold": 25
   }
   ```
   > Изменение `free_xp_per_1_gold` автоматически пересчитывает дочернюю опцию `convert_unit_xp_cents_to_free_xp_cents_gold` в `SHOP → XP CONVERSION`!
4. **`featured_showcase`** — главная витрина `SHOP → FEATURED` (`promotion_commander`, `featured_commanders`, `top_seller_commanders`).
5. **`donation_products`** — карточки товаров за реальные деньги на `/shop` и для платёжных вебхуков.

---

## 3. Экономика прокачки Тиров I–X — `server/economy_config.json`

Оригинальные таблицы `wad.pack` из китайского билда NetEase 35732 содержали тестовые заглушки (`1` XP / `1` Silver). Все аутентичные цены Total War: Arena вынесены в `server/economy_config.json`:

- `price_multiplier` — общий множитель цен (`1.0` = оригинал, `0.5` = распродажа -50%, `2.0` = хардкор).
- `unit_unlock_xp_by_tier` / `unit_silver_cost_by_tier` / `unit_replenish_full_silver_by_tier` — исследование, покупка и пополнение отрядов Тиров I–X.
- `equipment_xp_by_tier` / `equipment_silver_by_tier` — исследование и покупка снаряжения.
- `commander_tier_xp_by_tier` — стоимость тиров полководцев II–X (`800` → `2 200` → `5 500` → `13 000` → `28 000` → `55 000` → `100 000` → `175 000` → `280 000`).
- `consumable_silver_by_tier` / `consumable_gold_by_tier` — цены расходников.

> **Горячее применение (Hot-Overlay)**: редактируйте матрицу цен в **`/admin2` → «Экономика Тиров I–X»** и нажимайте *«Сохранить и применить»* — `server/shop_runtime.py` автоматически пересчитает `catalogue.json` и MD5-хеш `live.versions.json` в памяти **даже на Linux VPS без `wad.pack`**. Если рядом на диске присутствует `wad.pack`, доступна также полная пересборка базовых JSON кнопкой *«Пересобрать из wad.pack»* (или `python server/tools/generate_game_data.py`).

---

## 4. Переменные окружения (Docker / systemd / Cloud)

- `TWA_SERVER_NAME`, `TWA_MOTD`, `TWA_REGION`, `TWA_BIND_HOST`, `TWA_PUBLIC_HOST`
- `TWA_HTTP_PORT`, `TWA_XMPP_PORT`, `TWA_UDP_PORT`, `TWA_RELAY_PORT`, `TWA_VOICE_PORT`
- `TWA_ADMIN_KEY`, `TWA_WEBHOOK_SECRET`, `TWA_FREEKASSA_MERCHANT_ID`, `TWA_FREEKASSA_SECRET2`, `TWA_CHECKOUT_URL`, `TWA_STORE_CURRENCY`
- `TWA_DB_PATH`, `TWA_LOG_DIR`, `TWA_CONFIG_PATH`

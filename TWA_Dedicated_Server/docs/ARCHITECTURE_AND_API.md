# Архитектура протоколов и REST API

Все 5 сетевых сервисов работают внутри одного лёгкого асинхронного процесса (`server/run_server.py`, Python `asyncio` + `aiohttp`) с единой SQLite БД (WAL mode) и движком hot-reload плагинов.

---

## 1. Сетевые сервисы

| Сервис | Порт по умолчанию | Протокол | Реализация |
|--------|-------------------|----------|------------|
| HTTP REST, S3 Game Data, `/shop`, `/admin`, `/admin2` | `8000/TCP` | HTTP/1.1 + JSON/HTML | `server/app.py`, `server/handlers/*`, `server/admin_ui/*` |
| Dual XMPP (Уведомления + Чат/Друзья/MUC + Плагины) | `5222/TCP` | RFC 6120 XMPP (SASL PLAIN) | `server/xmpp_server.py` |
| Region Ping Echo | `55563/UDP` | Raw UDP Echo | `server/relay_server.py` |
| Lockstep Battle Relay | `55564/TCP` | `CAReconn01` Binary Framing | `server/relay_server.py` |
| Built-in Voice Chat Relay | `55565/UDP` | `TWAV` 16 kHz G.711 μ-law Room Relay | `server/voice_server.py` |

---

## 2. Ключевые HTTP-эндпоинты

### Для лаунчера и мониторинга
- `GET  /healthcheck` — проверка живости сервиса
- `GET  /api/server/info` — карточка сервера (название, MOTD, онлайн, очередь, бои, множитель VIP, число модов, порты)
- `POST /api/auth/register` / `POST /api/auth/login` / `GET /api/account/me` — аккаунты и сессии (с проверкой банов)
- `POST /api/server/set_active_player` — привязка активного токена перед запуском `Arena.exe`
- `GET  /api/mods/manifest` — список активных `.pack` модов (SHA-256) + манифест клиентского `client_lua`
- `GET  /api/mods/download/{filename}` — скачивание `.pack` мода
- `GET  /api/mods/client_lua` — скачивание серверного `twa_mod.lua` (если включён)

### Магазин, монетизация и классическая админка v1
- `GET  /shop`, `/store`, `/api/store/catalog`, `POST /api/promo/redeem`
- `POST /api/webhooks/donate`, `/api/webhooks/yookassa`, `/api/webhooks/freekassa`
- `GET  /admin`, `/api/admin/overview`, `/api/admin/players`, `POST /api/admin/grant`, `/api/admin/promos`, `/api/admin/donations`, `/api/admin/config`

### Control Center v2 (`/admin2` и `/api/admin2/*`, заголовок `X-Admin-Key`)
- `GET  /admin2` (`/control`, `/panel`) & `/admin2/assets/{app.css,app.js}` — веб-интерфейс v2
- `GET  /api/admin2/dashboard`, `POST /api/admin2/broadcast` — телеметрия и XMPP-рассылка в чат
- `GET  /api/admin2/players?q=&filter=all|online|vip|banned|staff` — список аккаунтов
- `POST /api/admin2/players/create`, `GET /api/admin2/players/{uid}`, `DELETE /api/admin2/players/{uid}`
- `POST /api/admin2/players/{uid}/update` — ресурсы (`+/-` и `=`), VIP, уровень `1–500`, ник, роль, заметки, статистика/MMR
- `POST /api/admin2/players/{uid}/password`, `/ban`, `/unban`, `/kick`, `/commander`, `/unit`, `/profile_action`
- `GET/POST /api/admin2/economy`, `/api/admin2/economy/save`, `POST /api/admin2/economy/rebuild_wad` — экономика Тиров I–X (hot-overlay)
- `GET/POST /api/admin2/maps`, `GET/POST /api/admin2/news`, `DELETE /api/admin2/news/{id}` — карты и новости
- `GET /api/admin2/mods`, `POST /api/admin2/mods/upload`, `POST /api/admin2/mods/build`, `POST /api/admin2/mods/{fn}/meta`, `GET /api/admin2/mods/{fn}/inspect`, `DELETE /api/admin2/mods/{fn}`
- `GET /api/admin2/plugins`, `GET /api/admin2/plugins/{name}`, `POST /api/admin2/plugins/save`, `/toggle`, `/reload`, `DELETE /api/admin2/plugins/{name}`
- `GET/POST /api/admin2/client_lua` — управление клиентским `twa_mod.lua`
- `GET  /api/admin2/logs`, `/api/admin2/audit`, `/api/admin2/backup/db` — логи, аудит и онлайн-бэкап SQLite

### Игровой клиент (`Arena.exe` / `game.dll` / `twa_mod.dll`)
- `GET  /gameid_registry/*`, `/public/server_list`, `/twa-game-data*/*.json` — автоконфигурация и 16 игровых JSON-таблиц (+ runtime hot-overlays)
- `POST /netease/login_netease`, `/refresh_xmpp`, `/tnc/*`, `GET /{bucket}/neteaseid/{uid}` — авторизация (с проверкой бана), XMPP и голосовой чат
- `POST /profile/`, `/event/`, `/property`, `/tutorial-progress/*`, `/v3/missions*`, `/news` — ангар, покупки, тиры, способности, косметика, задания, новости
- `POST /create_party`, `/invite_to_party`, `/respond_to_party_invitation`, `/v8/matchmake`, `/cancel`, `/force_queue`, `/check` — пати и матчмейкинг (`CAMM`)
- `POST /create`, `/get_games`, `/join`, `/change_game_settings`, `/start_game`, `/battle_check` — приватные лобби (`CACUGS`)
- `POST /enroll`, `/event`, `GET /battle_results/*` — арбитраж и награды после боя (`CASA` + хук плагинов `on_battle_reward`)
- `POST /replay_header`, `/list_replays`, `/set_favourite`, `/top_players`, `/player_percentile` — реплеи и рейтинги
- `PUT/GET /{bucket:user-storage|carpg-replays}/{key}` — S3-совместимое хранилище настроек и реплеев

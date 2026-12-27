# Total War: Arena — Open Dedicated Server (SA-MP Model)

> **Язык / Language:** **🇷🇺 Русский** | [🇬🇧 English](README.en.md)

Полностью автономный открытый кроссплатформенный выделенный сервер для **Total War: Arena** (билд `35732`), работающий одинаково на **Linux VPS (Ubuntu/Debian/CentOS/Rocky/Alma/Arch)**, **Docker** и **Windows**. Все веб-интерфейсы (`/shop`, `/admin`, `/admin2`) поддерживают мгновенное переключение языка **`RU | EN`** (по умолчанию Русский).

> **Никакого `wad.pack` или установленной игры на сервере не требуется!** Все игровые таблицы (`catalogue.json`, `mappings.json`, `validation.json`, `packages.json`, `maps.json` — 7 фракций, 25 полководцев, 317 юнитов Тиров I–X, 78 188 purchase options, 29 карт) уже предгенерированы в `server/data/` с восстановленными оригинальными ценами Total War: Arena.

---

## Что умеет сервер из коробки

- **Полный мультиплеер**: PvP (до 10v10 с добором ботов), Кооператив против ИИ (PvE), Отряды (Party до 4 игроков), Приватные и Публичные лобби (Custom Battles), ретранслятор боёв `CAReconn01` Lockstep.
- **Социальная часть и встроенный войс-чат (100% без NetEase)**: Dual XMPP (список друзей, поиск `Find Friends`, статусы онлайн, личные сообщения, чат отряда/лобби/боя) + собственный UDP Voice Relay (`55565/UDP`) для встроенного голосового чата.
- **Аутентичный ангар и прогрессия Тиров I–X**: 7 фракций, 25 полководцев, 317 юнитов, прокачка полководцев (Тиры I–X, очки талантов, древо способностей + `RESET`), прокачка отрядов и снаряжения, замена в строю (`REPLACE`), расходники (покупка и возврат), все 8 вкладок магазина (`XP Conversion 25:1`, `Silver 1:500`, `Bundles`, `Premium Time`, `Commanders`, `Premium Units`, `Cosmetics`: портреты, 3D-фоны ангара, краски отрядов), ежедневные задания, реплеи и рейтинги.
- **2-я панель управления высшего уровня — Control Center v2 (`/admin2`)** *(плюс классическая `/admin`)*:
  - **Живой дашборд** — онлайн, активные бои и лобби, расход RAM, размер БД, мгновенные объявления в игровой чат (`XMPP Broadcast`).
  - **Глубокое управление аккаунтами** — создание аккаунтов, постоянные/временные баны с немедленным киком, разбан, удаление, смена пароля/роли, добавление **и списание** (`+/-` и точные значения `=`) Золота/Серебра/Free XP/VIP, редактирование **уровня аккаунта `1–500`**, всех **25 полководцев** (тир `I–X`, TP, XP), всех **317 отрядов** и **MMR/статистики**.
  - **Студия экономики (`server/economy_config.json`)** — интерактивная матрица цен Тиров I–X и множитель цен с **горячим применением на лету без `wad.pack` и без перезапуска**.
  - **Студия модов и контента** — загрузка `.pack` drag-and-drop (до 256 МБ), онлайн-инспектор `PFH4`/`PFH5`, встроенный **PFH5 Mod Builder**, управление пулом боевых карт (`maps.json`) и новостями (`/news`).
  - **Плагины и Скрипты (IDE в браузере)** — серверные **Python-плагины** (`server/plugins/*.py`) с hot-reload (3 рабочих плагина в комплекте: чат-команды `/help`/`/online`/`/stats`/`/balance`, ивент `x2` наград, стартовый подарок) + редактор клиентского UI-скрипта **`twa_mod.lua`** для Lua VM внутри `Arena.exe`.
  - **Логи, аудит и бэкапы** — живой `server.log`, журнал действий админов (`admin_audit_log`) и онлайн-бэкап SQLite (`arena.db`) в 1 клик.
- **Готовая монетизация**: встроенный веб-магазин (`/shop`), промокоды, платёжные вебхуки для **ЮKassa**, **FreeKassa** и универсальный **HMAC-SHA256 Webhook** (Telegram/Discord-боты, Stripe, Boosty, собственный сайт).

---

## Быстрый старт

### Вариант 1: Linux VPS (Ubuntu / Debian / CentOS / Rocky / Arch) — 1 команда
```bash
cd TWA_Dedicated_Server
sudo bash deploy/install_linux.sh
```
Скрипт установит Python 3, создаст пользователя и `.venv`, сгенерирует случайные ключи `admin_api_key` / `webhook_secret`, откроет порты в UFW/firewalld и запустит systemd-сервис `twa-dedicated-server`.

### Вариант 2: Docker / Docker Compose
```bash
cd TWA_Dedicated_Server/deploy
cp .env.example .env
# Задайте TWA_ADMIN_KEY и TWA_WEBHOOK_SECRET в .env
docker compose up -d --build
```

### Вариант 3: Windows (ПК или Windows Server)
1. Запустите `deploy\install_windows.bat` (от имени Администратора для автонастройки Брандмауэра и генерации ключей).
2. Запускайте сервер двойным кликом по **`Start_Server.bat`**.

---

## Необходимые порты

| Порт | Протокол | Назначение |
|------|----------|------------|
| `8000` | TCP | HTTP API, игровые данные, `/shop`, `/admin`, `/admin2`, вебхуки, раздача модов и Lua |
| `5222` | TCP | Dual XMPP (уведомления, чат, друзья, пати, чат-команды плагинов) |
| `55563` | UDP | Ping Echo (проверка пинга региона клиентом) |
| `55564` | TCP | Lockstep Battle Relay (`CAReconn01`) |
| `55565` | UDP | Встроенный голосовой чат (`TWAV` Voice Relay — пати, лобби, бой) |

---

## Самопроверка сервера (9/9 Self-Check)

```bash
# Linux / macOS:
.venv/bin/python server/tests/test_server_selfcheck.py

# Windows:
.venv\Scripts\python.exe server\tests\test_server_selfcheck.py
```

---

## Полная документация

- [docs/CONFIGURATION.md](docs/CONFIGURATION.md) — настройка `server_config.json`, `shop_config.json`, экономики Тиров I–X (`economy_config.json`), карт и переменных окружения.
- [docs/MONETIZATION_AND_DONATIONS.md](docs/MONETIZATION_AND_DONATIONS.md) — Control Center v2 (`/admin2`), классическая `/admin`, магазин `/shop`, промокоды, ЮKassa, FreeKassa и HMAC-вебхуки.
- [docs/MODS_GUIDE.md](docs/MODS_GUIDE.md) — загрузка и сборка `.pack` модов (PFH5 Builder), серверные Python-плагины (API хуков) и клиентские Lua-скрипты (`twa_mod.lua`).
- [docs/DEPLOY_LINUX_AND_DOCKER.md](docs/DEPLOY_LINUX_AND_DOCKER.md) — развёртывание на Linux VPS, Docker, Nginx HTTPS (с поддержкой загрузки `.pack` до 256 МБ), Radmin VPN / ZeroTier и бэкапы.
- [docs/ARCHITECTURE_AND_API.md](docs/ARCHITECTURE_AND_API.md) — технический справочник протоколов и всех HTTP-эндпоинтов (включая `/api/admin2/*`).

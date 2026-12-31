# Total War: Arena — Open Dedicated Server & Launcher

> **Язык / Language:** **🇷🇺 Русский** | [🇬🇧 English](README.en.md)

Полностью открытая, кроссплатформенная серверная платформа и лаунчер для **Total War: Arena** (по принципу открытой экосистемы вроде SA-MP): любой администратор может развернуть собственный сервер на Windows, Linux VPS или в Docker, настроить экономику, монетизацию, моды и плагины, а игроки подключаются через единый открытый лаунчер по IP или домену.

> **Юридическое уведомление / Disclaimer**  
> Этот репозиторий содержит **только оригинальный открытый код** сервера, лаунчера, установщика, C++ прослойки сетевой платформы, открытого словаря/пака русской локализации интерфейса, конфигурационных шаблонов и документации.  
> В репозитории **нет** защищённых авторским правом файлов игры (`Arena.exe`, `game.dll`, оригинальных `*.pack` и других ресурсов Creative Assembly / SEGA / NetEase). Для игры игрокам требуется собственная копия клиента Total War: Arena.

---

## Что нового (последние релизы)

> Полная история изменений: **[CHANGELOG.md](CHANGELOG.md)**

- **`v1.7.4`** — **Авто-миграция клиентов с других лаунчеров (вкл. Ad-Arma) в 1 клик** без защищённых файлов (автопоиск чистого бэкапа `game.dll.*` + компактный 8 КБ манифест отката `foreign_game_dll_reverts.json` с жёсткой проверкой SHA-256, автоматическое восстановление `wad.pack.revival`/`*.pack.orig` и карантин `ad_arma.pack` + прокси-DLL в `_other_launcher_backup/`; 4 E2E-теста миграции + **15/15** автотестов).
- **`v1.7.3`** — **Исправлен слёт кнопок режимов и фильтра карт в ангаре после возврата из боя (`twa_mod.lua` v1.7.3)** (устранено обнуление флага валидности Lua-обёртки `game.dll` при передаче `nil` в `SetDisabled`, строгая типизация всех C++-вызовов `UIComponent` и проверка готовности `top_frame`/`play_button`; проверено вживую в `Arena.exe` после 3D-боя + **15/15** автотестов).
- **`v1.7.2`** — **Исправлено самообновление и перезапуск `TWA_Launcher.exe` на Windows** (убран конфликт `CREATE_NO_WINDOW | DETACHED_PROCESS`, ожидание родительского загрузчика PyInstaller `--onefile` + цикл повторов с `.old`-переименованием, очистка `_PYI_*`/`_MEI*`/`TCL_LIBRARY` при перезапуске и авто-UAC для защищённых папок вроде `Program Files`; живой E2E-тест `.exe` + **15/15** автотестов).
- **`v1.7.1`** — **Исправлен краш `game.dll+0x182741` при сборе ежедневных заданий (`button_claim`)** (runtime NULL-защита `IsComponentType` в `online_platform_netease.Release.dll`), исправлен перезапуск `twa_mod.lua` v1.7.1 после боя и улучшен `/v3/claim_mission_reward` с нативным окном наград (**15/15** автотестов + живая проверка в `Arena.exe`).
- **`v1.7.0`** — **Полная испанская локализация (`ES`)** всей игры (**`twa_loc_es.pack`**, `21 790` ключей по 90 `.loc`-таблицам), лаунчера, установщика, внутриигрового оверлея `twa_mod.lua` v1.7 и веб-панелей `/admin2`, `/shop`, `/admin` (`RU | EN | ES`), плюс **автообновления из GitHub Releases с галочками** отдельно для **Сервера** (в `/admin2 → Система и Бэкапы`, с ожиданием окончания боёв и защитой БД/конфигов) и **Лаунчера** (с атомарной самозаменой `.exe`) (**15/15** автотестов).
- **`v1.6.0`** — **Нативное внутриигровое подменю выбора карт с галочками (все 16 карт + `Все` / `Новые (4)`)** прямо рядом с «ИГРАТЬ», **умный серверный матчмейкер по пересечению фильтров игроков** (режимы ∩ карты) и синхронизированный мульти-выбор галочками в `TWA_Launcher.exe` (**14/14** автотестов).
- **`v1.5.0`** — **Выбор режима и карты прямо в ангаре игры, лаунчере и чате (`/mode`, `/map`, `/maps`)**, разблокированы **4 скрытые карты** (**Оазис, Чанбань, Везувий, Микале** — всего **16 полей боя × 2 режима = 32 варианта**), **Классический режим (1 жизнь)** теперь работает и с ИИ-ботами (runtime-фикс краша `game.dll+0x4254df`), плюс **железобетонная изоляция модов** через `data/_twa_mod_cache/` (**13/13** автотестов).
- **`v1.4.0`** — Результаты боёв вынесены из RAM в SQLite (`battle_results`, 0 байт в памяти), добавлена ротация `server.log` (`RotatingFileHandler`), фоновая автоочистка старых данных и панель управления хранением + `VACUUM` в `/admin2 → Система и Бэкапы` (**12/12** автотестов).
- **`v1.3.1`** — Полноценный бесшовный реконнект посреди боя (`CAReconn01`: 35с grace-окно, 1 МБ TX-буфер досылки, точный `server_rx`, защита от half-open сокетов) + фикс `OverflowError` валют в `/admin2`.
- **`v1.3.0`** — **Полная 100% открытая русификация игры** (`twa_loc_ru.pack`: `22 772` переведённых ключа по `90` таблицам `.loc`, `0` ошибок разметки).
- **`v1.2.0`** — Снижение потребления RAM сервера на **82%** (`286 МБ → ~36–52 МБ` на Linux VPS), `TCP_NODELAY` в боевом релее, ступенчатый антибрутфорс по IP (`5м → 15м → 1ч → 24ч`) и вкладка **🕘 История серверов** в лаунчере.
- **`v1.1.0 / v1.1.1`** — Бесплатный децентрализованный P2P-маяк (BitTorrent Mainline DHT + LAN UDP `55566`) и парольный доступ на серверы (`🔒` / `🔓`).

---

## Состав репозитория

| Папка | Назначение |
|---|---|
| [`TWA_Dedicated_Server/`](TWA_Dedicated_Server/) | Кроссплатформенный выделенный сервер (Python `asyncio` + SQLite), двуязычный (RU/EN) веб-магазин `/shop`, Админ-панель v1 `/admin`, **Центр управления v2 `/admin2`**, система плагинов и модов, Docker/Linux/Windows установщики и документация на RU/EN. |
| [`TWA_Launcher/`](TWA_Launcher/) | Открытый лаунчер и установщик для игроков (Windows GUI: `TWA_Launcher.exe` и `TWA_Installer.exe` + исходники на Python и C++), автопоиск клиента, безопасный патчер с бэкапом и разблокировкой `.pack`-модов, автообновление списка серверов, интерфейс RU/EN, встроенный русификатор игры и переключатель языка клиента. |

---

## Ключевые возможности

### Выделенный сервер (`TWA_Dedicated_Server`)
- **6 сетевых сервисов в одном лёгком процессе (~40–50 МБ RAM в простое, работает даже на VPS с 300 МБ свободной памяти и 1 vCPU):**
  - `TCP 8000` — HTTP REST API, Game Data S3, `/shop`, `/admin`, `/admin2`, вебхуки оплаты.
  - `TCP 5222` — Dual XMPP (уведомления профиля + друзья, группы, приватный и групповой чат).
  - `UDP 55563` — UDP-пингер регионов.
  - `TCP 55564` — Lockstep Battle Relay (`CAReconn01`).
  - `UDP 55565` — Встроенный голосовой чат (Voice Relay).
  - `UDP 55566` + **Глобальный P2P DHT-маяк** — бесплатное автообнаружение серверов в Интернете (BitTorrent Mainline DHT BEP-5, без центрального VPS) и в локальной сети / Radmin VPN.
- **Парольный доступ (`🔒 Пароль` / `🔓 Открытый`):** опциональный `server_password` (в `server_config.json`, `TWA_SERVER_PASSWORD` или в `/admin2`) с полной серверной проверкой при регистрации, входе и запуске игры.
- **Аутентичная игровая логика:**
  - Полные цены и прогрессия Tier I–X (`server/economy_config.json`), исследование/покупка отрядов, экипировки, расходников, способностей, скинов/красителей, 3D-фонов, иконок профиля и конвертация опыта (`25 Unit XP + 1 Gold -> 25 Free XP`).
  - Все 6 фракций, все 25 полководцев, 317 отрядов, PvP с умным добором ботов, Co-op vs AI, Приватные лобби (Custom Battles), реплеи, ежедневные задания и таблицы лидеров.
- **Двуязычные веб-интерфейсы (`RU | EN`, по умолчанию Русский):**
  - **Мастер-панель управления (`/admin2`):** телеметрия, аккаунты и модерация (бан/кик/удаление/сброс пароля, полный Инспектор игрока), экономика Tier I–X на лету (без `wad.pack`), магазин/VIP/промокоды, студия `.pack`-модов и PFH4/PFH5-инспектор, Python-плагины с hot-reload (`chat_commands`, `weekend_double_xp`, `welcome_gift`), клиентский `twa_mod.lua`, живые логи, аудит и онлайн-бэкап SQLite `arena.db`.
  - **Классическая админка (`/admin`)** и **Веб-магазин (`/shop`)** с мгновенным переключением `RU | EN`.

### Открытый лаунчер и установщик (`TWA_Launcher`)
- **Переключение языка `RU | EN`:** выбор языка (Русский по умолчанию / English) сразу при установке в `TWA_Installer.exe` и мгновенная смена в шапке `TWA_Launcher.exe`.
- **Автообновление и автопоиск серверов (как в SA-MP):** вкладки **★ Избранное / 🌐 Интернет (Маяк) / 📡 Локальная сеть (LAN) / 🕘 История** (с очисткой истории и статусом онлайн/офлайн), колонка доступа (`🔓 Открытый` / `🔒 Пароль`) с запросом пароля, ручная кнопка `↻ Обновить` и автообновление (`Выкл / 10–60с`, по умолчанию `20с`).
- **Полная русификация игры и выбор языка клиента (`RU ↔ EN`):** встроенный открытый русификатор (`twa_loc_ru.pack`, **`22 772` ключа по `90` таблицам `.loc`** — ~100% всего текста игры) + импорт стороннего `local_ru.pack` в 1 клик. Оригинальный `local_en.pack` не изменяется — переключение между русским и английским происходит мгновенно перед запуском.
- **Без NetEase и с открытым моддингом:** полная замена закрытой платформы NetEase открытой C++ DLL (`native_platform/online_platform_netease.cpp`), встроенный голосовой чат и 1-байтовый патч `game.dll` для загрузки любых неподписанных `.pack`-модов сообщества (с автосохранением резервной копии `.orig.bak`).

---

## Быстрый старт

### 1. Запуск сервера

#### Windows
```bat
cd TWA_Dedicated_Server
deploy\install_windows.bat
Start_Server.bat
```
При первом запуске автоматически создастся `server/server_config.json` из шаблона `server/server_config.example.json` и виртуальное окружение `.venv`.

#### Linux VPS (Ubuntu / Debian / CentOS — автоустановка с `systemd`)
```bash
cd TWA_Dedicated_Server
chmod +x deploy/install_linux.sh start_server.sh
sudo ./deploy/install_linux.sh
```

#### Docker Compose
```bash
cd TWA_Dedicated_Server/deploy
cp .env.example .env
# Задайте TWA_ADMIN_KEY и TWA_WEBHOOK_SECRET в .env
docker compose up -d --build
```

Веб-интерфейсы (во всех доступен переключатель `RU | EN`):
- Центр управления сервером: `http://<IP_СЕРВЕРА>:8000/admin2`
- Классическая админка: `http://<IP_СЕРВЕРА>:8000/admin`
- Веб-магазин для игроков: `http://<IP_СЕРВЕРА>:8000/shop`
- Проверка здоровья: `http://<IP_СЕРВЕРА>:8000/healthcheck`

### 2. Подключение игрока (Windows)
1. Запустите `TWA_Launcher/TWA_Installer.exe`, выберите язык лаунчера и язык игры, дождитесь автопоиска папки игры и нажмите **УСТАНОВИТЬ И НАСТРОИТЬ**.
2. Откройте `TWA_Launcher/TWA_Launcher.exe`.
3. Выберите сервер (или добавьте новый по `IP:Порт`), войдите/создайте аккаунт на вкладке **Аккаунт и VIP** и нажмите **▶ ИГРАТЬ**.

---

## Самопроверка сервера (10/10 автотестов)

```bash
cd TWA_Dedicated_Server
python server/tests/test_server_selfcheck.py
```

---

## Документация

| Раздел | Русский | English |
|---|---|---|
| Обзор сервера | [TWA_Dedicated_Server/README.md](TWA_Dedicated_Server/README.md) | [TWA_Dedicated_Server/README.en.md](TWA_Dedicated_Server/README.en.md) |
| Настройка и `/admin2` | [CONFIGURATION.md](TWA_Dedicated_Server/docs/CONFIGURATION.md) | [docs/en/CONFIGURATION.md](TWA_Dedicated_Server/docs/en/CONFIGURATION.md) |
| Монетизация и донаты | [MONETIZATION_AND_DONATIONS.md](TWA_Dedicated_Server/docs/MONETIZATION_AND_DONATIONS.md) | [docs/en/MONETIZATION_AND_DONATIONS.md](TWA_Dedicated_Server/docs/en/MONETIZATION_AND_DONATIONS.md) |
| Моды, `.pack` Builder и плагины | [MODS_GUIDE.md](TWA_Dedicated_Server/docs/MODS_GUIDE.md) | [docs/en/MODS_GUIDE.md](TWA_Dedicated_Server/docs/en/MODS_GUIDE.md) |
| Архитектура и API | [ARCHITECTURE_AND_API.md](TWA_Dedicated_Server/docs/ARCHITECTURE_AND_API.md) | [docs/en/ARCHITECTURE_AND_API.md](TWA_Dedicated_Server/docs/en/ARCHITECTURE_AND_API.md) |
| Деплой на Linux и Docker | [DEPLOY_LINUX_AND_DOCKER.md](TWA_Dedicated_Server/docs/DEPLOY_LINUX_AND_DOCKER.md) | [docs/en/DEPLOY_LINUX_AND_DOCKER.md](TWA_Dedicated_Server/docs/en/DEPLOY_LINUX_AND_DOCKER.md) |
| Руководство игрока (Лаунчер) | [README_PLAYERS.md](TWA_Launcher/README_PLAYERS.md) | [README_PLAYERS.en.md](TWA_Launcher/README_PLAYERS.en.md) |

---

## Лицензия

Проект распространяется под лицензией **MIT** — см. [LICENSE](LICENSE).

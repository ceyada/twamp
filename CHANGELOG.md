# Что нового / Changelog

## v1.7.5 — Защита от OOM-краша на экране спавна, рабочая таблица TAB в Классике, фикс 16-й карты и ротация ежедневных заданий

### Что нового (RU)
- **Исправлен краш на экране выбора точки спавна после нескольких боёв подряд (`online_platform_netease.cpp` / `online_platform_netease.Release.dll`):**
  - Разобран дамп `0xC0000005` по адресу `game.dll+0x002AEFA2` (фрагментация 4 ГБ виртуальной памяти 32-битного `Arena.exe` после 4–5 карт подряд → `CreateTexture` возвращает `E_OUTOFMEMORY 0x8007000E`, и проверка `0x111554B0` принудительно вызывала фатальный `abort` вместо штатного освобождения текстур, как для `D3DERR_OUTOFVIDEOMEMORY`).
  - Добавлена 1-байтовая runtime-защита `apply_d3d_oom_recovery_guard()` в открытой `online_platform_netease.Release.dll` (`game.dll+0x11554BD`: `74 10 -> 74 15`), перенаправляющая `E_OUTOFMEMORY` в штатный путь освобождения памяти Warscape без изменения `game.dll` на диске.
- **Восстановлена таблица очков (`TAB`) в режиме «Классика» (`server/tools/generate_game_data.py` → `server/data/game_config.json`):**
  - Добавлен полный аутентичный блок `game_client_config.battle_points_config["*"]` (все 17 категорий `battle_points_multipliers`, 23 типа отрядов `unit_type_reward_modifiers`, 14 `stat_buff_rewards`, `participation_points_brackets` и `misc_multipliers`), без которого движок умножал все очки на `0.0`.
  - Каждый из 18 множителей откалиброван по дизассемблированным формулам `BattlePointsCalculator` и проверен вживую в 3D-бою «Классика» на Рубиконе (все 4 графы — Агрессия, Защита, Поддержка, Захват и `Σ` — считают реалистично на оригинальной шкале TWA).
- **Исправлен плавающий баг неактивной 16-й карты (`Перевал Августа`) в фильтре карт (`client_patch/twa_mod.lua` v1.7.5):**
  - Выявлена причина в движке Warscape: `m_root` пересортировывал дочерние виджеты по приоритету лениво только при следующем `CreateComponent`, из-за чего последний (16-й) чекбокс оставался на индексе `MROOT[04]` **за фоновой панелью** `twa_map_panel` (`MROOT[14]`), темнел и не нажимался до появления другого всплывающего окна.
  - Все 16 чекбоксов и 3 кнопки управления теперь удочерены напрямую в `twa_map_panel` (`twa_map_panel:Adopt(...)`, приоритет `260`/`270` + `twa_zsort_sentinel`), а длинный тултип кнопки `КАРТЫ` скрывается при открытом подменю и больше не перекрывает верхние чекбоксы и кнопку `Готово`.
- **Разнообразные ежедневные задания с ротацией и настоящей заменой (`server/missions_catalog.py`, `database.py`, `casa_handler.py`, `packages.json`):**
  - Вместо 4 статичных заданий добавлен пул из **60 аутентичных заданий** (все локализации проверены на 100% по `EN`, `RU`, `ES`) по 4 слотам: Бои/Победы (`pb`/`wb`), Убийства/Урон (`kill`/`dmg`), Опыт отряда/Свободный опыт (`uxp`/`fxp`) и Фракционные испытания (Рим, Греция, Варвары, Карфаген, Китай, Персия, Гладиаторы), с учётом тиров и фракций игрока и гарантией неповторения вчерашнего набора.
  - Заработала настоящая бесплатная замена задания (`/v3/reroll_mission` подбирает новое задание из пула и учитывает лимит `rerolls_used` в БД) + добавлен 5-й пакет награды `mission_reward_large` (`30 000` серебра + `1 200` свободного опыта) и корректный учёт прогресса после боя.
- **Проверки:** живой сквозной тест в `Arena.exe` (ротация 4 заданий в ангаре, клик по 16-й карте `ffff -> 7fff -> ffff` даже поверх вкладки «Отряды», реальная откалиброванная таблица `TAB` по всем 20 игрокам в «Классике») + **15/15** автотестов сервера.

### What's New (EN)
- **Fixed consecutive-match spawn-screen OOM crash (`online_platform_netease.cpp` / `online_platform_netease.Release.dll`):**
  - Analyzed minidump `0xC0000005` @ `game.dll+0x002AEFA2`: after 4–5 consecutive maps, 32-bit VA fragmentation caused D3D `CreateTexture` to return `E_OUTOFMEMORY (0x8007000E)`, hitting a forced fatal abort at `0x111554BD` instead of Warscape's graceful texture eviction path (`D3DERR_OUTOFVIDEOMEMORY`).
  - Added 1-byte runtime guard `apply_d3d_oom_recovery_guard()` in open-source `online_platform_netease.Release.dll` (`game.dll+0x11554BD: 74 10 -> 74 15`), routing `E_OUTOFMEMORY` cleanly through Warscape's built-in recovery path without touching on-disk `game.dll`.
- **Fixed Classic-mode in-battle TAB scoreboard showing all zeros (`server/tools/generate_game_data.py` → `server/data/game_config.json`):**
  - Populated full `game_client_config.battle_points_config["*"]` (all 17 `battle_points_multipliers`, 23 `unit_type_reward_modifiers`, 14 `stat_buff_rewards`, `participation_points_brackets`, `misc_multipliers`), verified against `game.dll` disassembly (`0x105974c0..0x105991fc`) and live-calibrated in Classic 3D combat so Aggression, Defense, Support, Capture, and Total match authentic Total War: Arena scales.
- **Fixed intermittent inactive 16th map checkbox (`Passage of Augustus`) in the map filter submenu (`client_patch/twa_mod.lua` v1.7.5):**
  - Root-caused Warscape's lazy `m_root` child Z-sorting: the final (16th) created checkbox stayed at `MROOT[04]` behind `twa_map_panel` (`MROOT[14]`), appearing dimmed and unclickable until another popup triggered a re-sort.
  - Adopted all 16 checkboxes and 3 action buttons directly as children of `twa_map_panel` (`prio 260/270` + `twa_zsort_sentinel`) and suppressed `twa_map_btn`'s tooltip while the submenu is open.
- **Rotating Diverse Daily Missions Pool & Real Reroll (`server/missions_catalog.py`, `database.py`, `casa_handler.py`, `packages.json`):**
  - Replaced the 4 static hardcoded daily missions with a 60-mission pool (100% verified across EN/RU/ES `.loc` packs) across 4 distinct slots (Battles/Wins, Kills/Damage, Unit/Free XP, Faction Challenges), tailored to player tiers/factions and guaranteed never to repeat yesterday's set.
  - Implemented real `/v3/reroll_mission` swapping with persistent daily `rerolls_used` tracking, added `mission_reward_large` (`30,000` Silver + `1,200` Free XP), and wired full post-battle progress tracking across all objective types.
- **Verified live** in `Arena.exe` (rotating missions, 16th map checkbox `ffff -> 7fff -> ffff` even over the Units tab, calibrated Classic TAB scoreboard across all 20 players) + **15/15** server self-checks PASS.

---

## v1.7.4 — Авто-миграция клиентов с других лаунчеров (вкл. Ad-Arma) в 1 клик без конфликтов

### Что нового (RU)
- **Авто-перепрошивка `game.dll` после чужих лаунчеров в 1 клик без единого защищённого файла (`launcher/game_patcher.py`, `client_patch/foreign_game_dll_reverts.json`):**
  - В открытом репозитории и лаунчере по-прежнему **0 байт** оригинальных файлов SEGA/CA: вместо хранения 24 МБ `game.dll` используется компактный 8 КБ манифест отката (`foreign_game_dll_reverts.json`, 94 диапазона) с жёсткой криптографической проверкой **SHA-256** (`reverted_sha256 == vanilla_sha256`).
  - При установке или нажатии «Пропатчить клиент в 1 клик» патчер сначала ищет в папке игры любой чистый бэкап `game.dll.*` с оригинальным SHA-256 (`build 35732`), а если его нет — автоматически откатывает патч стороннего лаунчера (`Ad-Arma` и др.) в памяти к чистому оригиналу, сохраняет `game.dll.orig.bak`, применяет патч TWAMP и повторно сверяет итоговый **SHA-256** (с безопасной атомарной заменой и копией старого `game.dll` в `_other_launcher_backup/`).
  - Неизвестные/повреждённые `game.dll`, которые не сходятся по SHA-256 с оригиналом, по-прежнему безопасно отклоняются без изменения файла.
- **Автоматическая очистка «хвостов» сторонних лаунчеров без потери данных:**
  - Восстанавливает оригинальный `data/wad.pack` из `data/wad.pack.revival` и любые `data/*.pack` из `data/*.pack.orig`.
  - Переносит конфликтные чужие пакеты (`data/ad_arma.pack`) и сторонние прокси-DLL (`version.dll`, `winmm.dll`, `dinput8.dll`, `dxgi.dll`, `ws2_32.dll`, `winhttp.dll`, `dsound.dll`, `dbghelp.dll` — ни один из них не входит в оригинальный клиент игры) в карантинную папку `_other_launcher_backup/`.
- **Индикация статуса авто-миграции в UI лаунчера и установщика (`RU | EN | ES`):**
  - `TWA_Launcher.exe` и `TWA_Installer.exe` теперь показывают понятный статус `патч другого лаунчера (авто-миграция готова ✓)` и счётчик найденных хвостов вместо ошибки `custom`.
- **Проверки:** 4 сквозных E2E-сценария миграции на реальном `game.dll` (полная миграция `Ad-Arma` без бэкапа, миграция через найденный `game.dll.revival`, строгий отказ на неизвестном бинарнике, прямой откат `restore_vanilla_backup`) + **15/15** автотестов сервера.

### What's New (EN)
- **1-Click Automatic Client Migration from Third-Party Launchers (incl. Ad-Arma) with Zero Copyrighted Files (`launcher/game_patcher.py`, `client_patch/foreign_game_dll_reverts.json`):**
  - Keeps the open-source repository 100% free of copyrighted SEGA/CA game binaries: instead of bundling a 24 MB `game.dll`, ships a compact ~8 KB revert manifest (`foreign_game_dll_reverts.json`, 94 byte ranges) guarded by strict **SHA-256** verification (`reverted_sha256 == vanilla_sha256`).
  - Automatically scans the game folder for any valid `game.dll.*` vanilla backup first; if none exists, reverts third-party `game.dll` patches (`Ad-Arma` build 35732) in memory back to verified vanilla SHA-256, saves `game.dll.orig.bak`, archives the previous DLL to `_other_launcher_backup/`, and atomically applies the verified TWAMP patch.
  - Unknown/corrupted `game.dll` binaries that fail SHA-256 verification are strictly rejected without modifying the file.
- **Automatic Third-Party Leftover Cleanup (Non-Destructive Quarantine):**
  - Restores vanilla `data/wad.pack` from `data/wad.pack.revival` and any `data/*.pack` from `data/*.pack.orig`.
  - Quarantines conflicting foreign packs (`data/ad_arma.pack`) and third-party root proxy DLLs (`version.dll`, `winmm.dll`, `dinput8.dll`, `dxgi.dll`, etc. — confirmed absent in vanilla Total War: Arena) into `_other_launcher_backup/`.
- **Clear 3-Language UI Status (`RU | EN | ES`):** Both `TWA_Launcher.exe` and `TWA_Installer.exe` display `other launcher patch (1-click auto-migration ready ✓)` and leftover count instead of a generic `custom` error.
- **Verified:** 4 E2E migration tests against real vanilla `game.dll` + **15/15** server self-checks PASS.

---

## v1.7.3 — Фикс слёта кнопок режимов и фильтра карт в ангаре после возврата из боя (`twa_mod.lua`)

### Что нового (RU)
- **Исправлен баг после боя, при котором пропадали галочки режимов (`Территория` / `Классика`), кнопка `КАРТЫ` уезжала в центр экрана и переставала реагировать на клики (`twa_mod.lua` v1.7.3):**
  - Выявлена точная причина на уровне движка `game.dll` (`0x102DED90`): после возврата из боя `twa_timer_tick` срабатывал раньше `twa_timer_fast`, когда `twa_boxes_locked` ещё была `nil`, и `box:SetDisabled(nil)` сбрасывал внутренний флаг валидности Lua-обёртки движка (`byte [wrapper+4] = 0`). После этого все дальнейшие вызовы `m_root:Find("top_frame")` и таймеры `twa_timer_tick` / `twa_timer_fast` переставали работать до перезапуска игры.
  - Переменная `twa_boxes_locked` теперь всегда инициализируется как `false`, во все вызовы C++ `UIComponent` (`SetDisabled`, `SetVisible`, `SetState`, `SetStateText`, `SetTooltipText`) передаются строго типизированные значения (никогда `nil`), добавлена проверка готовности `top_frame` / `play_button` до создания виджетов, а `twa_timer_fast` регистрируется раньше `twa_timer_tick`.
- **Проверки:** живой сквозной тест в `Arena.exe` (**ангар → 3D-бой → выход обратно в ангар → клик по `КАРТЫ: ВСЕ (16) ▾`** — галочки режимов и кнопка карт на своих местах, подменю 16 карт открывается, `0` ошибок в `twa_mod.log`) + **15/15** автотестов сервера.

### What's New (EN)
- **Fixed post-battle Hangar UI corruption where mode checkboxes vanished and the Maps button floated to screen center unresponsive (`twa_mod.lua` v1.7.3):**
  - Root-caused in `game.dll` (`0x102DED90`): returning from battle caused `twa_timer_tick` to fire before `twa_timer_fast` while `twa_boxes_locked` was still `nil`, passing `nil` into `box:SetDisabled(nil)` and permanently clearing CA's internal `LuaWrapper->valid` flag (`byte [wrapper+4] = 0`), breaking `m_root:Find("top_frame")` and halting both Lua timer callbacks for the rest of the session.
  - Initialized `twa_boxes_locked = false`, enforced strict boolean/string typing across every `UIComponent` C++ binding call, guarded widget creation until `top_frame` / `play_button` are mounted, and registered `twa_timer_fast` ahead of `twa_timer_tick`.
- **Verified live** in `Arena.exe` (Hangar → 3D battle → return to Hangar → click `MAPS` button → 16-map submenu opens cleanly with `0` Lua errors) + **15/15** server self-checks PASS.

---

## v1.7.2 — Исправление автообновления и перезапуска `TWA_Launcher.exe` на Windows

### Что нового (RU)
- **Исправлено самообновление `TWA_Launcher.exe` из GitHub Releases (`launcher/updater.py`):**
  - Устранён конфликт флагов Windows `CreateProcess` (`CREATE_NO_WINDOW | DETACHED_PROCESS`), из-за которого скрипт замены завершался с кодом `1` и не заменял `.exe` (оставляя `TWA_Launcher.exe.new` и `TWA_Launcher.exe.swap.bat` на диске).
  - Учтена двухпроцессная архитектура PyInstaller `--onefile`: помощник обновления (`PowerShell` UTF-8 с BOM + `.bat` fallback в `%TEMP%`) теперь ждёт завершения **обоих** процессов (дочернего Python и родительского загрузчика PyInstaller), выполняет цикл до 50 попыток с безопасным NTFS-переименованием старого файла в `.old` и гарантированно заменяет `TWA_Launcher.exe` даже в папках с кириллицей, пробелами и спецсимволами.
  - Добавлена очистка унаследованных переменных PyInstaller 6 (`_PYI_*`, `_MEI*`, `TCL_LIBRARY`, `TK_LIBRARY`, `PYTHONHOME`, `PYTHONPATH` и временного `_MEIPASS` из `PATH`) перед перезапуском лаунчера — и в автообновлении, и при запуске лаунчера из `TWA_Installer.exe`.
  - Добавлен автоматический запрос прав администратора (**UAC `runas`**), если `TWA_Launcher.exe` установлен в защищённую папку вроде `C:\Program Files`, а также автоматическая уборка устаревших `.new`/`.old`/`.swap.bat` при запуске лаунчера и диагностический лог `%TEMP%\twa_launcher_update.log`.
- **Проверки:** живой E2E-тест скомпилированного PyInstaller `--onefile` `.exe` в папке с кириллицей и кавычками (атомарная замена с 1-й попытки + видимый перезапуск окна `TWA_Launcher.exe`, `0` остаточных файлов) + **15/15** автотестов сервера.

### What's New (EN)
- **Fixed Windows `TWA_Launcher.exe` GitHub Auto-Updater self-swap & relaunch (`launcher/updater.py`):**
  - Fixed invalid Win32 `CreateProcess` flag combination (`CREATE_NO_WINDOW | DETACHED_PROCESS`) that caused the swap helper to exit with code `1`, leaving `TWA_Launcher.exe.new` behind without replacing or relaunching the launcher.
  - Properly handles PyInstaller `--onefile` two-process locking: the UTF-8-BOM PowerShell helper (with `.bat` fallback in `%TEMP%`) waits for both the child Python process and the PyInstaller parent bootloader to exit, retries up to 50 times with NTFS `.old` rename fallback, and supports Unicode/Cyrillic/quote folder paths cleanly.
  - Strips inherited PyInstaller 6 runtime variables (`_PYI_*`, `_MEI*`, `TCL_LIBRARY`, `TK_LIBRARY`, `PYTHONHOME`, `PYTHONPATH`, and `_MEIPASS` from `PATH`) on relaunch in both `launcher/updater.py` and `launcher/installer_gui.py`.
  - Automatically requests UAC elevation (`runas`) when installed in write-protected folders such as `C:\Program Files`, cleans stale `.new`/`.old`/`.swap.bat` artifacts on startup, and logs swap diagnostics to `%TEMP%\twa_launcher_update.log`.
- **Verified live** end-to-end with a real compiled PyInstaller `--onefile` binary in a Cyrillic + quote path (swapped on attempt 1 + visible GUI relaunch confirmed) + **15/15** server self-checks PASS.

---

## v1.7.1 — Фикс краша при сборе ежедневных заданий (`button_claim`) и стабильный перезапуск `twa_mod.lua` после боя

### Что нового (RU)
- **Исправлен краш `0xC0000005` при нажатии «ЗАБРАТЬ» (`button_claim`) в ежедневных заданиях (`online_platform_netease.Release.dll`):**
  - В движке CA build `35732` по адресу `game.dll+0x182741` (Lua-функция `IsComponentType`) при клике по динамически скрываемым кнопкам (`button_claim` после боя) происходило разыменование нулевого указателя `mov eax, [ecx]` (`ECX == NULL`).
  - Добавлена безопасная 6-байтная runtime NULL-защита в `online_platform_netease.Release.dll` (без изменения `game.dll` на диске), возвращающая `false` вместо падения клиента.
- **Исправлена ошибка `twa_mod.lua:270` при возврате из боя в ангар (`twa_mod.lua` v1.7.1):**
  - Добавлен безопасный повторный поиск существующих виджетов (`m_root:Find(...)`) перед `CreateComponent`, защищён вызов `CurrentState()` и убран лишний перехват `ComponentLClickUp` (клики по кнопкам фильтра карт полностью обрабатываются безопасным 100мс-поллером без вмешательства в `export_advice.luac`).
- **Улучшен серверный сбор наград `/v3/claim_mission_reward` (`profile_handler.py`, `database.py`):**
  - Поддержка вложенного `request.mission_key`, возврат точных событий начисления Серебра и Свободного опыта (`events` + `saved`) и XMPP-уведомление `profile_updated` — в игре сразу всплывает нативное окно «ПОЛУЧЕНО» (`ПРИНЯТЬ ВСЕ`).
- **Проверки:** живой тест клика **`ЗАБРАТЬ`** в `Arena.exe` (0 крашей, нативное окно наград, 0 ошибок в `twa_mod.log`) + **15/15** автотестов сервера.

### What's New (EN)
- **Fixed `0xC0000005` crash when claiming Daily Missions (`button_claim`) (`online_platform_netease.Release.dll`):** Added a 6-byte runtime NULL-guard for CA build `35732`'s `IsComponentType` (`game.dll+0x182741`) so clicking dynamically-destroyed UI buttons safely returns Lua `false` instead of dereferencing NULL (zero changes to on-disk `game.dll`).
- **Fixed post-battle reload error in `twa_mod.lua` v1.7.1:** Reuses existing `m_root` widgets cleanly after returning from battle, guards `CurrentState()`, and removes redundant `ComponentLClickUp` hook interference with `export_advice.luac`.
- **Enhanced `/v3/claim_mission_reward`:** Accepts nested `request.mission_key`, returns exact Silver + Free XP `events` deltas + `saved`, and pushes XMPP `profile_updated` so the native reward popup displays immediately.
- **Verified live** in `Arena.exe` (zero crash, native reward popup confirmed) + **15/15** server self-checks PASS.

---

## v1.7.0 — Полная локализация на испанский язык (ES: игра + лаунчер + Lua + веб-панели) и автообновления с GitHub (Сервер + Лаунчер)

### Что нового (RU)
- **Полная 100% открытая локализация игры на испанский язык (`twa_loc_es.pack`):**
  - Собран чистый оверлейный пакет **`twa_loc_es.pack`** (**`21 790`** переведённых ключей по всем **`90`** `.loc`-таблицам, **`0`** ошибок разметки/тегов `[[...]]`/`%d`/`%s`/`||`) + открытый словарь `TWA_Launcher/tools/es_dictionary.json` и сборщик `TWA_Launcher/tools/build_es_loc_pack.py`.
  - Вживую проверено в `Arena.exe`: все испанские акценты (`áéíóúñ¡¿`) чётко рендерятся шрифтом Hypatia (`EJÉRCITOS`, `APRENDER`, `REPETICIONES`, `TIENDA`, `JUGAR`, `JUGAR CONTRA HUMANOS`).
- **Поддержка 3 языков (`RU | EN | ES`) во всём ПО (документация оставлена на RU/EN):**
  - **`TWA_Launcher.exe` и `TWA_Installer.exe`**: добавлена кнопка **`ES`** в шапке и выбор языка клиента игры **Русский (RU) / English (EN) / Español (ES)** с автоустановкой `twa_loc_es.pack` и 100% паритетом всех ключей `i18n.py` (`RU == EN == ES`).
  - **Внутриигровой оверлей (`twa_mod.lua` v1.7)**: автоопределение языка `ru / es / en`, переводы режимов (`Territorio`, `Clásico`), всех 16 карт в подменю, кнопок (`Todos (16)`, `Nuevos (4)`, `Listo`) и счётчика онлайна (`%d en línea, %d en cola`).
  - **Веб-панели сервера**: добавлена кнопка **`ES`** и полный испанский перевод в Мастер-панель **`/admin2`**, классическую админку **`/admin`** и веб-магазин **`/shop`**, а также испанские названия карт (`name_es`) в `/api/server/info` и в команде чата `/map`.
- **Автообновления из GitHub Releases (с галочками для Сервера и Лаунчера!):**
  - **Выделенный сервер (`server/updater.py` + `/admin2 → Система и Бэкапы`):** галочки «Проверять обновления с GitHub автоматически», «Автоматически загружать и устанавливать новые релизы» и «Ждать завершения активных боёв перед перезапуском», ручные кнопки проверки и установки, поддержка Git и tarball-режима с железобетонной защитой `arena.db`, конфигов, `mods/` и `s3_storage/`.
  - **Лаунчер (`launcher/updater.py` + `TWA_Launcher.exe`):** галочки «Проверять новые релизы с GitHub при запуске» (вкл. по умолчанию) и «Автоматически скачивать и устанавливать обновления» (выкл. по умолчанию) на вкладке «Клиент, Язык и Моды», бейдж **`⬇ Обновление vX.Y.Z`** в шапке, проверка PE-заголовка/размера и чистая атомарная самозамена `.exe` с перезапуском на Windows.
- **Автотесты:** расширены до **15/15 PASS** (включая проверку `/api/admin2/updates`, защиту конфигов/БД при tarball-обновлении, испанские карты/веб-панели и 3-языковой паритет `RU == EN == ES`).

### What's New (EN)
- **Complete Open-Source Spanish Game Localization (`twa_loc_es.pack`):** `21,790` translated keys across all `90` vanilla `.loc` tables (`0` markup/tag errors), open-source dictionary (`tools/es_dictionary.json`) & builder (`tools/build_es_loc_pack.py`), live-verified in `Arena.exe`.
- **Trilingual UI (`RU | EN | ES`) Across All Tools:**
  - `TWA_Launcher.exe` & `TWA_Installer.exe`: `RU | EN | ES` UI switcher + 3-language in-game client selector (`RU / EN / ES`) with 100% i18n key parity.
  - In-game Hangar overlay (`twa_mod.lua` v1.7): automatic `ru / es / en` detection with Spanish modes (`Territorio`, `Clásico`), all 16 maps, submenu buttons, and online/queue counter.
  - Server web interfaces: full Spanish (`ES`) switch in Master Control Center `/admin2`, `/shop`, and `/admin`, plus `name_es` battlefield names in `/api/server/info` & `/map`.
- **GitHub Releases Auto-Updater (with checkboxes for BOTH Server & Launcher):**
  - **Server (`server/updater.py` + `/admin2 → System & Backups`):** checkboxes for auto-check, auto-install, and waiting for active battles before restart; safe git & tarball updater preserving `arena.db`, configs, `mods/`, and `s3_storage/`.
  - **Launcher (`launcher/updater.py` + `TWA_Launcher.exe`):** checkboxes for auto-check on startup & auto-download/install, header update pill (`⬇ Update vX.Y.Z`), PE/size validation, and atomic Windows self-swap & relaunch.
- **Self-Checks:** expanded to **15/15 PASS** + live `Arena.exe` Spanish visual verification.

---

## v1.6.0 — Внутриигровое подменю выбора карт с галочками, умный серверный матчмейкер по пересечению фильтров и полная синхронизация лаунчера

### Что нового (RU)
- **Полноценное внутриигровое подменю фильтра карт с галочками (`twa_mod.lua` v1.6):**
  - Прямо рядом с кнопкой **«ИГРАТЬ»** кнопка **`[ КАРТЫ: ВСЕ (16) ▼ ]`** открывает нативную тёмную панель-подменю Total War: Arena с **16 чекбоксами всех полей боя** (в 2 колонки) и кнопками быстрого выбора **`[ ВСЕ (16) ]`**, **`[ НОВЫЕ (4) ]`** (Оазис, Чанбань, Везувий, Микале) и **`[ ГОТОВО ]`**.
  - Рядом с «ИГРАТЬ» — живые чекбоксы режимов **`[✓] Территория`** и **`[✓] Классика`**. Всё работает на русском и английском языках автоматически.
  - Компактная 16-битная маска карт (`"mask":"ffff"`, всего ~54 байта в RPC `/v2/rpc/queue_modes?unwrap`) мгновенно синхронизируется с сервером и учитывает отключённые админом карты (`enabled_mask`).
- **Умный серверный матчмейкер по пересечению фильтров (`server/handlers/mm_party_handler.py`):**
  - Каждый тикет в PvP и PvE очереди хранит выбранные игроком множества **режимов** и **карт** (`preferred_maps_json` в SQLite `profiles` с безопасной авто-миграцией).
  - При сборе боя сервер вычисляет **точное пересечение** режимов и карт между игроками в очереди: совместимые игроки автоматически попадают в один бой на общую карту/режим, а несовместимые фильтры никогда не кидают игрока на снятую карту или нежелательный режим!
  - Изменение галочек прямо во время поиска обновляет активный тикет на лету.
- **Лаунчер и установщик (`TWA_Launcher.exe` / `TWA_Installer.exe`):**
  - Патчер клиента сразу устанавливает полный комплект (`game.dll` + `online_platform_netease.Release.dll` с фиксом Классики и войс-чатом + `twa_mod.dll` + `twa_mod.lua` v1.6 + `twa_loc_ru.pack`), а при каждом запуске автообновляет `twa_mod.lua`.
  - В интерфейсе лаунчера также добавлены галочки **`Территория` / `Классика`** и всплывающее окно мульти-выбора карт с галочками (RU/EN, 242 ключа).
- **Расширенные команды чата (`/map`):** поддержка списков и инкрементальных правок (`/map оазис, чанбань`, `/map +везувий`, `/map -рубикон`, `/map all`).
- **Автотесты:** расширены до **14/14 PASS** (включая живую проверку пересечения фильтров нескольких игроков в PvP и живой тест кликов по подменю в `Arena.exe`).

### What's New (EN)
- **Native In-Game 16-Map Checkbox Submenu (`twa_mod.lua` v1.6):** Clicking `[ MAPS: ALL (16) ▼ ]` next to PLAY opens a native dark Total War panel with 16 map checkboxes (`All (16)`, `New (4)`, `Done`) paired with live `Territory` / `Classic` checkboxes, synced via a compact 4-hex bitmask (`"mask":"ffff"`).
- **Smart Multi-Player Intersection Matchmaking (`mm_party_handler.py`):** Server computes exact `(modes ∩ maps)` intersections across queued PvP & PvE tickets so compatible players match together on shared maps/modes while incompatible filters never force unwanted maps/modes; respects Admin v2 `disabled_maps` & `allowed_modes`.
- **Launcher Multi-Map Checkboxes & Auto-Fresh Client Patch (`TWA_Launcher.exe`):** Matching mode checkboxes + 16-map filter dialog (RU/EN, 242 keys) and automatic `twa_mod.lua` sync on launch.
- **Multi-Map Chat Commands:** `/map oasis, changban`, `/map +vesuvius`, `/map -rubicon`, `/map all`.
- **Self-checks:** expanded to **14/14 PASS** + live `Arena.exe` visual & click verification.

---

## v1.5.0 — Выбор режима и карты в игре/лаунчере, 4 скрытые карты (всего 32 варианта), Классика с ботами и полная изоляция модов

### Что нового (RU)
- **Разблокированы 4 скрытые карты + все 16 полей боя в 2 режимах (`32` варианта!):**
  - В открытую ротацию (матчмейкинг, Приватные лобби и `/admin2`) добавлены 4 ранее скрытых, но физически полностью готовых карты из клиента: **Оазис (`oasis`)**, **Чанбань (`changban`)**, **Везувий (`vesuvius`)** и **Микале (`mycale`)** — все 4 проверены в живых боях!
  - Все 16 полей боя теперь доступны в **обоих режимах**: **Территория** (респавн и захват точек) и **Классика** (1 жизнь, захват вражеской базы).
- **Классический режим (1 жизнь) теперь работает и с ИИ-ботами (`online_platform_netease.Release.dll`):**
  - Исправлен баг движка CA build `35732` (`game.dll+0x4254df` — разыменование NULL-указателя зоны респавна ИИ на классических картах) с помощью безопасного 6-байтного runtime-фикса в памяти (без изменения хэша `game.dll` на диске).
  - Добавлена автозагрузка `twa_mod.dll` из `online_platform_netease.Release.dll`, благодаря чему внутриигровая панель выбора режима и карты работает автоматически у всех игроков.
- **Выбор режима боя и конкретной карты сразу в 4 местах:**
  - **Прямо в ангаре игры** (`twa_mod.lua` v1.5): чекбоксы **`Территория`** / **`Классика`**, нативная кнопка **`[ КАРТА: Случайная / Оазис / Чанбань / Везувий / Микале / ... ]`** (клик переключает карту и сразу сохраняет на сервер) и счётчик онлайна/очереди — всё автопереводится на RU/EN!
  - **В лаунчере (`TWA_Launcher.exe`)**: компактные выпадающие списки **Режим боя** и **Карта** (RU/EN) с мгновенной синхронизацией через `/api/player/match_prefs` и `/api/server/set_active_player`.
  - **В игровом чате (`server/plugins/chat_commands.py`)**: живые команды `/mode territory|classic|all`, `/map <название|random>` (понимает русские и английские названия) и `/maps`.
  - **В Приватном лобби (`Custom Battles`)**: все 32 варианта карт (16 Территория + 16 Классика) доступны напрямую в стандартном меню выбора карты.
- **Железобетонная изоляция модов между серверами (`TWA_Launcher`):**
  - Скачанные серверные `.pack`-моды теперь кэшируются в изолированной папке `data/_twa_mod_cache/<server_slug>/`, а перед каждым запуском в `data/` подкладываются (hardlink/copy) **только** моды текущего сервера (чужие `srvmod_*.pack` убираются из `data/`).
  - Гарантирована 100% изоляция даже для `movie`-паков (`type=4`), которые движок подхватывает автоматически — моды сервера А никогда не попадут на сервер Б!
- **Автотесты:** расширены до **13/13 PASS** + живая проверка всех 4 скрытых карт, классики с ботами и кликов по внутриигровому UI.

### What's New (EN)
- **Unlocked 4 hidden battlefields + Classic mode across all 16 maps (32 playable presets):** **Oasis**, **Changban**, **Vesuvius**, and **Mycale** are now playable alongside all 12 standard maps in both **Territory (Respawn)** and **Classic (1 Life / Base Capture)** modes (live-verified in-game).
- **Classic mode with AI bots fixed (`online_platform_netease.Release.dll`):** Safe 6-byte runtime null-guard for CA build `35732`'s AI crash at `game.dll+0x4254df` when Territory respawn zones are empty, plus automatic `twa_mod.dll` initialization.
- **Mode & Map Selector everywhere:**
  - **In-game Hangar bar (`twa_mod.lua` v1.5, auto RU/EN):** live `Territory` / `Classic` checkboxes + clickable native `[ MAP: Random / Oasis / Changban / Vesuvius / Mycale / ... ]` selector button.
  - **TWA Launcher (`TWA_Launcher.exe`):** Battle Mode & Map dropdowns synced via `GET/POST /api/player/match_prefs` and `/api/server/set_active_player`.
  - **In-game Chat Commands:** `/mode [territory|classic|all]`, `/map <name|random>`, `/maps`.
  - **Custom Battles / Private Lobby:** all 32 map presets selectable natively.
- **Bulletproof per-server mod isolation:** Server `.pack` mods are cached in `data/_twa_mod_cache/<server_slug>/` and only the active server's mods are staged into `data/` on launch — preventing even `movie`-type (`type=4`) `.pack` mods from ever bleeding into other servers.
- **Self-checks:** expanded to **13/13 PASS**.

---

## v1.4.0 — Хранение результатов боёв на диске, ротация логов и автоочистка (`/admin2`)

### Что нового (RU)
- **Результаты боёв перенесены из RAM на диск (`battle_results` в SQLite `arena.db`):**
  - `0 байт` в оперативной памяти (устранены словари `SAVED_BATTLE_RESULTS` / `LAST_USER_BATTLE_RESULT` в `casa_handler.py`).
  - Итоги боёв сохраняются после перезапуска сервера и автоматически удаляются при удалении аккаунта.
- **Ротация `server.log` (`RotatingFileHandler`):**
  - Лог больше не может бесконечно забить диск (по умолчанию `10 МБ × 3` архива, лимиты применяются **на лету** без перезапуска).
- **Фоновая автоочистка старых данных (`maintenance` в `server_config.json`):**
  - По расписанию чистит просроченные `battle_results` (14 дн.), `replays` (30 дн. / макс. 50 на игрока, **избранные реплеи никогда не удаляются**), старые `sessions` (30 дн. / макс. 5 на игрока), `admin_audit_log` (90 дн.) и истёкшие записи `ip_bruteforce`.
- **Новые настройки в Про-Админке (`/admin2` → «Система и Бэкапы», RU + EN):**
  - Живая статистика диска (`arena.db`, `server.log`, `s3_storage`) и счётчики всех таблиц.
  - Настройка всех сроков/лимитов хранения и ротации лога прямо в браузере + кнопки **«Очистить сейчас»** и **«Очистить + сжать БД (VACUUM)»**.
- **Автотесты:** расширены до **12/12 PASS**.

### What's New (EN)
- Moved post-battle results from RAM into disk-backed SQLite table `battle_results` (0 B RAM, survives restarts).
- Replaced `FileHandler` with live-configurable `RotatingFileHandler` (`log_max_mb` × `log_backup_count`).
- Added scheduled retention cleanup for `battle_results`, `replays` (preserving favourites), `sessions`, `admin_audit_log`, and expired `ip_bruteforce` records, plus full management UI & manual `VACUUM` trigger in `/admin2 -> System & Backups` (RU/EN). Expanded self-checks to **12/12**.

---

## v1.3.1 — Бесшовный реконнект посреди боя (`CAReconn01`) и фикс переполнения в `/admin2`

### Что нового (RU)
- **Полноценное переподключение `CAReconn01` в бою (`server/relay_server.py`):**
  - Комната боя больше не закрывается мгновенно при обрыве TCP — сервер держит **35-секундное grace-окно** и продолжает буферизовать тики в скользящий **1 МБ TX-буфер досылки**.
  - При `is_reconnect=1` сервер находит сессию по `(session_id, session_secret)`, отвечает точным `server_rx` (проходит проверку `0x10c4d42b` в `game.dll`), не дублирует `SERVER_MESSAGE_VERSION (0x0D)` и мгновенно досылает все пропущенные байты тиков от `client_rx_bytes`.
  - Добавлена защита от **half-open** сокетов (через счётчик `generation`).
- **Фикс `/admin2`:** ограничение вводимых чисел валюты/опыта в `/api/admin2/players/{uid}/update`, устранившее `OverflowError` для 64-битного SQLite INTEGER.

### What's New (EN)
- Implemented full `CAReconn01` mid-battle TCP reconnect (`35s` grace period, 1 MiB TX replay buffer, exact `server_rx_bytes`, no duplicate `0x0D`, and half-open socket handoff).
- Clamped Admin v2 currency/XP inputs to prevent SQLite 64-bit `OverflowError`.

---

## v1.3.0 — Полная 100% открытая русификация игры (`twa_loc_ru.pack`)

### Что нового (RU)
- **Полный перевод клиента игры:** с `2 621` ключа (7.8%) до **`22 772` переведённых ключей across 90 таблиц `.loc`** (`4.96 МБ`, **~100%** всего реального текста игры: все 380 отрядов и описания, все 1 251 строк умений полководцев и 3 482 строк умений отрядов, 1 833 предмета снаряжения, 1 080 расходников, 3 286 элементов UI, 582 настройки, 1 253 задания, 494 достижения, 146 описаний карт, 170 подсказок загрузки, 1 083 боевые реплики и др.).
- **Нулевые ошибки разметки (`qa_skipped = 0`):** все теги `[[col:...]]`, `[[img:...]]`, плейсхолдеры `%d`/`%s`/`%n`/`%.1f` и разделители `||` проверены автоматически; в `build_ru_loc_pack.py` защищён регистр спецификаторов на заглавных кнопках.
- Компактный опенсорс-формат словаря `by_hash` в `tools/ru_dictionary.json` (без хранения оригинальных английских текстов CA).

### What's New (EN)
- Expanded open-source Russian localization pack (`twa_loc_ru.pack`) from 2,621 to **22,772 translated keys across 90 `.loc` tables** (~100% of all real game text, 0 tag/placeholder QA errors) using compact hash-indexed `ru_dictionary.json`.

---

## v1.2.0 — Снижение RAM сервера на 82%, `TCP_NODELAY`, антибрутфорс по IP и «История серверов»

### Что нового (RU)
- **Оптимизация RAM сервера (`286 МБ` → `~36–52 МБ` на Linux VPS!):**
  - 78 183 записей `po_actions` вынесены из Python-словаря в SQLite-индекс (`.catalog_index.sqlite` + LRU-кэш).
  - Раздача тяжёлых JSON (`catalogue.json`, `validation.json` и runtime-оверлея) переведена на `web.FileResponse` с диска + `malloc_trim(0)` на Linux.
- **Улучшенный боевой релей (`TCP 55564`):** включён `TCP_NODELAY` + `SO_KEEPALIVE`, ровный drift-free цикл тиков и параллельная рассылка `asyncio.gather`.
- **Ступенчатый антибрутфорс паролей по IP (`server/security.py`):**
  - Блокировка по реальному IP сокета (не по логину): каждые 5 промахов → **5 мин → 15 мин → 1 ч → 24 ч** (`HTTP 429` + `Retry-After`), полный сброс при успешном входе + эндпоинты `/api/admin2/security/bans` и `/unban`.
- **Вкладка `🕘 История` в `TWA_Launcher`:** автозапись всех посещённых серверов, проверка статуса Онлайн/Офлайн, добавление в Избранное, кнопка «Очистить историю» и понятный вывод таймера при `HTTP 429` (RU/EN).

### What's New (EN)
- Cut live Linux server RAM after player login by **82%** (`286 MB -> 52 MB`) via SQLite-indexed `po_actions`, on-disk `.runtime_cache/`, `web.FileResponse` streaming, and `malloc_trim(0)`.
- Enabled `TCP_NODELAY` and drift-free parallel tick dispatch in `relay_server.py`.
- Added progressive IP-based anti-bruteforce (`5m -> 15m -> 1h -> 24h`, reset on login, HTTP `429`) and **🕘 History** sub-tab with Clear History button in `TWA_Launcher`.

---

## v1.1.1 — Улучшенная сходимость глобального BitTorrent DHT-маяка

### Что нового (RU / EN)
- Увеличена глубина Kademlia-обхода на сервере (`beacon_service.py`) и в лаунчере (`beacon_client.py`) с 4 до **8 адаптивных раундов (`batch=12`)**, анонс в **16** ближайших узлов и добавлен bootstrap-узел `dht.libtorrent.org:25401` — подтверждено **3/3 (100%)** стабильное автообнаружение реального VPS через глобальный DHT за ~4.5 сек.

---

## v1.1.0 — Decentralized P2P Server Beacon & Password-Protected Servers

### Zero-Cost Automatic Server Discovery ("Internet Beacon" + LAN Beacon)
- **Global P2P BitTorrent Mainline DHT Beacon (BEP-5)** (`server/beacon_service.py` + `launcher/beacon_client.py`):
  - Completely free, zero-registration, zero central server required!
  - Every Dedicated Server with `beacon_enabled: true` automatically announces its `http_port` on the global 20M-node BitTorrent Mainline DHT under marker `twamp-server-beacon-v1` (customizable for private communities/clans).
  - `TWA_Launcher.exe` queries the global DHT on the new **🌐 Internet (Beacon)** tab, discovers live server `IP:Port` addresses worldwide, and verifies each via `GET /api/server/info`.
  - Also supports optional zero-cost GitHub seed list (`community_servers.json`) for networks that filter UDP.
- **Instant LAN / Radmin VPN UDP Beacon (`UDP 55566`)**:
  - Dedicated servers answer `TWAMP_DISCOVER_V1` broadcasts in milliseconds so players on local networks, Hamachi, or Radmin VPN see servers immediately under **📡 Local Network (LAN)**.
- **SA-MP-Style Server Browser Sub-Tabs**:
  - **★ Favorites** | **🌐 Internet (Beacon)** | **📡 Local Network (LAN)** + 1-click **★ Add to Favorites** button.

### Password-Protected Private Servers (`🔒` / `🔓`)
- **Server-Side Enforcement**:
  - New `server_password` setting in `server_config.json`, `TWA_SERVER_PASSWORD` env var, and **Master Control Center v2 (`/admin2` -> Server Settings)** (hot-applied without restart).
  - Enforced via `X-Server-Password` header on `/api/auth/register`, `/api/auth/login`, `/api/server/set_active_player`, and `/api/server/verify_password` (`403` when missing/invalid).
  - `GET /api/server/info` exposes public `"password_protected": true/false` without ever leaking the password.
- **Launcher Lock Indicator & Password Flow**:
  - New **Access** column (`🔓 Open` / `🔒 Locked`) in the server browser and banner.
  - Automatic masked password prompt + per-server password storage (`server_passwords.json`) with automatic re-prompt if an admin changes the server password.
- **Expanded Self-Check Suite**: `server/tests/test_server_selfcheck.py` now runs **10/10** automated tests covering password enforcement and LAN beacon discovery.

---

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

/* Total War: Arena — Control Center v2 Internationalization (RU default / EN) */
(() => {
  const EXACT = {
    // Login & Brand
    'Панель управления сервером высшей категории. Введите': 'Master server administration panel. Enter',
    'из': 'from',
    'Введите ключ администратора...': 'Enter admin API key...',
    'Войти в панель управления': 'Sign In to Control Center',
    'Магазин (/shop)': 'Web Store (/shop)',
    'Классическая админка (/admin)': 'Classic Admin (/admin)',
    'Подключено': 'Connected',
    'Выход': 'Sign Out',
    '↻ Обновить': '↻ Refresh',

    // Sidebar Groups & Tabs
    'Мониторинг': 'Monitoring',
    'Дашборд': 'Dashboard',
    'Дашборд сервера': 'Server Dashboard',
    'Аккаунты и игроки': 'Accounts & Players',
    'Экономика и магазин': 'Economy & Store',
    'Экономика Тиров I–X': 'Tier I–X Economy',
    'Магазин, VIP, Промо': 'Shop, VIP & Promos',
    'Магазин, VIP и Промокоды': 'Shop, VIP & Promo Codes',
    'Контент и расширения': 'Content & Extensions',
    'Моды и Контент': 'Mods & Content',
    'Моды и Новый Контент': 'Mods & Custom Content',
    'Плагины и Скрипты': 'Plugins & Scripts',
    'Администрирование': 'Administration',
    'Настройки сервера': 'Server Settings',
    'Логи и Аудит': 'Logs & Audit',
    'Система и Бэкапы': 'System & Backups',

    // Tab Subtitles
    'Живая телеметрия, онлайн-игроки, бои и быстрое управление': 'Live telemetry, online players, battles & quick controls',
    'Живая телеметрия, онлайн-игроки, активные бои и объявления': 'Live telemetry, online players, active battles & broadcasts',
    'Редактирование балансов (+/- и =), уровня 1–500, полководцев, отрядов, баны и удаление': 'Edit balances (+/- & =), level 1–500, commanders, units, bans & deletion',
    'Множитель цен, стартовый капитал, награды за бой и таблица цен по тирам (hot-overlay)': 'Price multiplier, starter balance, battle rewards & tier price table (hot-overlay)',
    'Витрина FEATURED, VIP-пакеты, наборы, донат-товары /shop и промокоды': 'FEATURED showcase, VIP packages, bundles, /shop donation items & promo codes',
    'Загрузка .pack, PFH4/PFH5-инспектор, PFH5 Mod Builder, пул карт и новости': '.pack upload, PFH4/PFH5 inspector, PFH5 Mod Builder, map pool & news',
    'Серверные Python-плагины с hot-reload и клиентский UI-скрипт twa_mod.lua': 'Hot-reload server Python plugins & client UI script twa_mod.lua',
    'Параметры сети, матчмейкинга, платёжных шлюзов и экспертный JSON-редактор': 'Network, matchmaking, payment gateways & expert JSON editor',
    'Живой поток server.log и журнал всех действий администраторов': 'Live server.log stream & full administrator audit log',
    'Онлайн-резервное копирование SQLite (arena.db) и системная диагностика': 'Online SQLite backup (arena.db) & system diagnostics',

    // Dashboard
    'Онлайн-игроки (': 'Online Players (',
    'Все аккаунты →': 'All Accounts →',
    'Объявление в игровой чат (XMPP Broadcast)': 'In-Game Chat Announcement (XMPP Broadcast)',
    'Отправитель': 'Sender',
    'Текст объявления': 'Announcement text',
    'Например: Через 10 минут начинается ивент x2 Опыт и Серебро!': 'e.g. Double XP & Silver event starts in 10 minutes!',
    'Также добавить в ленту новостей (/news)': 'Also publish to news feed (/news)',
    'Отправить в чат': 'Send Broadcast',
    'Активные бои (Lockstep Relay)': 'Active Battles (Lockstep Relay)',
    'Приватные лобби (Custom Battles)': 'Private Lobbies (Custom Battles)',
    'Онлайн сейчас': 'Online Now',
    'Всего аккаунтов': 'Total Accounts',
    'Активные бои': 'Active Battles',
    'Активный VIP': 'Active VIP',
    'Доход (Донаты)': 'Donation Revenue',
    'Моды .pack': '.pack Mods',
    'Активные плагины': 'Active Plugins',
    'База данных': 'Database',
    'Сейчас нет игроков в сети (XMPP).': 'No players currently online (XMPP).',
    'Активных боёв сейчас нет.': 'No active battles right now.',
    'Приватных лобби сейчас нет.': 'No active custom lobbies right now.',

    // Players
    'Поиск по логину, нику или ID...': 'Search by username, display name or ID...',
    'Все': 'All',
    'Онлайн': 'Online',
    'Баны': 'Banned',
    'Персонал': 'Staff',
    'Найти': 'Search',
    '+ Создать аккаунт': '+ Create Account',
    'Аккаунт / Ник': 'Account / Nick',
    'Статус': 'Status',
    'Ур.': 'Lv.',
    'Ресурсы (Золото / Серебро / FXP)': 'Resources (Gold / Silver / FXP)',
    'Прогресс / MMR': 'Progress / MMR',
    'Действия': 'Actions',
    'Аккаунты не найдены': 'No accounts found',
    'Активен': 'Active',
    'Бан': 'Ban',
    'Разбан': 'Unban',
    'Открыть': 'Open',
    'Убрать': 'Revoke',
    'Выдать': 'Grant',
    'Применить': 'Apply',
    'Задать XP': 'Set XP',
    'Кик': 'Kick',
    'Инспектор': 'Inspect',
    'Нет': 'None',

    // Economy
    'Глобальные коэффициенты и стартовая экономика': 'Global Multipliers & Starter Economy',
    'Все изменения применяются мгновенно на лету (hot-overlay), без перезапуска сервера и даже без': 'All changes apply instantly on the fly (hot-overlay), without restarting the server or needing',
    'Пересобрать из wad.pack': 'Rebuild from wad.pack',
    'Пересобрать базовые JSON из wad.pack': 'Rebuild base JSONs from wad.pack',
    'Сохранить и применить': 'Save & Apply',
    'Множитель всех цен (Тиры I–X)': 'Global Price Multiplier (Tiers I–X)',
    '0.5× (Скидка 50%)': '0.5× (50% Off)',
    '1.0× (Оригинал)': '1.0× (Authentic)',
    '2.0× (Хардкор)': '2.0× (Hardcore)',
    'Коэффициент пополнения премиум-отрядов': 'Premium Unit Replenish Factor',
    'VIP-множитель наград за бой (напр. 1.5 = +50%)': 'VIP Battle Reward Multiplier (e.g. 1.5 = +50%)',
    'Стартовый капитал новых аккаунтов': 'Starter Balance for New Accounts',
    'Золото': 'Gold',
    'Серебро': 'Silver',
    'Своб. опыт': 'Free XP',
    'VIP дней': 'VIP Days',
    'Награды за бой (Победа / Поражение)': 'Battle Rewards (Win / Loss)',
    'Победа Серебро': 'Win Silver',
    'Пораж. Серебро': 'Loss Silver',
    'Победа Unit XP': 'Win Unit XP',
    'Пораж. Unit XP': 'Loss Unit XP',
    'Победа Cmd XP': 'Win Cmd XP',
    'Пораж. Cmd XP': 'Loss Cmd XP',
    'Победа Free XP': 'Win Free XP',
    'Пораж. Free XP': 'Loss Free XP',
    'Матрица цен по Тирам I–X (в обычных игровых единицах)': 'Tier I–X Price Matrix (in standard display units)',
    'Клиенты получат новые цены автоматически при следующем входе': 'Clients receive updated prices automatically on next login',
    'Тир': 'Tier',
    'Отряд XP': 'Unit XP',
    'Отряд Серебро': 'Unit Silver',
    'Пополнение Серебро': 'Replenish Silver',
    'Снаряж. XP': 'Equip XP',
    'Снаряж. Серебро': 'Equip Silver',
    'Тир Полководца XP': 'Commander Tier XP',
    'Расходник Серебро': 'Consumable Silver',
    'Расходник Золото': 'Consumable Gold',

    // Shop & Promos
    'Курсы обмена и витрина FEATURED': 'Conversion Rates & FEATURED Showcase',
    'Сохранить магазин': 'Save Shop',
    'Серебра за 1 Золото (SHOP → SILVER)': 'Silver per 1 Gold (SHOP → SILVER)',
    'Своб. опыта за 1 Золото (XP CONVERSION)': 'Free XP per 1 Gold (XP CONVERSION)',
    'Главный промо-полководец (баннер FEATURED)': 'Hero Promo Commander (FEATURED Banner)',
    'Рекомендуемые полководцы (через запятую)': 'Featured Commanders (comma-separated)',
    'Хиты продаж (через запятую)': 'Top Sellers (comma-separated)',
    'Создать промокод': 'Create Promo Code',
    'Код': 'Code',
    'Лимит (0=∞)': 'Max Uses (0=∞)',
    'Описание': 'Description',
    'Подарок от администрации': 'Gift from administration',
    'Создать': 'Create',
    'VIP-пакеты (SHOP → PREMIUM TIME)': 'VIP Packages (SHOP → PREMIUM TIME)',
    '+ Добавить VIP': '+ Add VIP',
    'ID / Имя': 'ID / Name',
    'Дней': 'Days',
    'Цена (Золото)': 'Cost (Gold)',
    'Наборы магазина (SHOP → BUNDLES)': 'Shop Bundles (SHOP → BUNDLES)',
    '+ Добавить набор': '+ Add Bundle',
    'Имя': 'Name',
    'VIP дн': 'VIP d',
    'Донат-товары веб-магазина (/shop)': 'Web Store Donation Products (/shop)',
    '+ Добавить товар': '+ Add Product',
    'Сохранить все изменения магазина': 'Save All Shop Changes',
    'Название': 'Title',
    'Цена': 'Price',
    'Бейдж': 'Badge',
    'Активные промокоды': 'Active Promo Codes',
    'Награда': 'Reward',
    'Исп.': 'Used',
    'Нет промокодов': 'No promo codes',
    'История транзакций и выдач': 'Transactions & Grants History',
    'Время': 'Time',
    'Игрок': 'Player',
    'Источник': 'Source',
    'Выдано': 'Granted',
    'Сумма': 'Amount',
    'Транзакций пока нет': 'No transactions yet',

    // Mods & Maps & News
    'Загрузить .pack мод на сервер': 'Upload .pack Mod to Server',
    'Лаунчер автоматически синхронизирует включённые .pack по SHA-256 и подключает в': 'Launcher automatically syncs enabled .pack mods via SHA-256 and mounts them in',
    'Раздача модов включена': 'Mod distribution enabled',
    'Перетащите файл': 'Drop a',
    'сюда или нажмите для выбора': 'file here or click to browse',
    'Поддерживаются PFH4 / PFH5 архивы Total War (до 256 МБ)': 'Supports Total War PFH4 / PFH5 archives (up to 256 MB)',
    'Версия': 'Version',
    'Описание мода': 'Mod description',
    'Новые текстуры, баланс отрядов или карты...': 'Custom textures, unit balance or maps...',
    'Обязательный для входа': 'Required to join',
    'Загрузить .pack': 'Upload .pack',
    'Конструктор нового .pack мода (PFH5 Builder)': 'New .pack Mod Builder (PFH4/PFH5)',
    'Соберите готовый': 'Build a ready-to-use',
    'архив прямо в браузере из текстовых / Lua / UI / DB-файлов.': 'archive right in the browser from text / Lua / UI / DB files.',
    'Имя .pack': '.pack Name',
    'Кастомный контент сервера': 'Custom server content',
    '+ Добавить файл в .pack': '+ Add File to .pack',
    'Собрать и опубликовать .pack': 'Build & Publish .pack',
    'Установленные .pack моды (': 'Installed .pack Mods (',
    'Файл .pack': '.pack File',
    'Размер': 'Size',
    'Модов .pack пока нет — загрузите файл или соберите новый в PFH5 Builder': 'No .pack mods yet — upload a file or build one in the Mod Builder',
    'Пул боевых карт (maps.json)': 'Battle Maps Pool (maps.json)',
    'Сохранить пул карт': 'Save Map Pool',
    'Карта по умолчанию в Приватном лобби': 'Default Map in Private Lobby',
    'Новости игры (/news)': 'In-Game News (/news)',
    'Заголовок': 'Title',
    'Обновление сервера v2.0': 'Server Update v2.0',
    'Ссылка (опц.)': 'Link (optional)',
    'Текст новости': 'News text',
    'Описание патча, нового ивента или турнира...': 'Patch notes, event or tournament details...',
    'Закрепить сверху': 'Pin to top',
    'Опубликовать новость': 'Publish News',
    'Пользовательских новостей нет (в игре отображается стандартный MOTD).': 'No custom news items (default MOTD is displayed in-game).',

    // Plugins & Scripts
    'Серверные Python-плагины': 'Server Python Plugins',
    'Клиентский Lua-скрипт (twa_mod.lua)': 'Client Lua Script (twa_mod.lua)',
    'Плагины (': 'Plugins (',
    '+ Новый': '+ New',
    'Шаблон: Чат': 'Template: Chat',
    'Шаблон: Ивент': 'Template: Event',
    'Включён': 'Enabled',
    'Выключен': 'Disabled',
    'Вкл': 'On',
    'Выкл': 'Off',
    'Удалить': 'Delete',
    'Доступные хуки:': 'Available hooks:',
    'Выберите плагин слева или создайте новый...': 'Select a plugin on the left or create a new one...',
    'Консоль вывода плагинов:': 'Plugin output console:',
    '(консоль плагинов пока пуста)': '(plugin console is empty)',
    'Клиентский UI-скрипт': 'Client UI Script',
    '(внутри Lua VM игры Arena.exe)': '(inside Arena.exe Lua VM)',
    'Выполняется в реальной игре через': 'Runs inside the live game via',
    '! Позволяет добавлять виджеты, кнопки, текст и модификации интерфейса ангара через': '! Lets you add widgets, buttons, text and hangar UI tweaks via',
    'и': 'and',
    'Публиковать игрокам через лаунчер': 'Publish to players via Launcher',
    'Сохранить Lua': 'Save Lua',
    'Client Lua: ВКЛ': 'Client Lua: ON',
    'Client Lua: выкл': 'Client Lua: off',
    'Hot-reload активен': 'Hot-reload active',

    // Config
    'Основные параметры сервера (server_config.json)': 'Core Server Settings (server_config.json)',
    'Сохранить настройки': 'Save Settings',
    'Название сервера': 'Server Name',
    'Регион': 'Region',
    'Public Host (auto или IP)': 'Public Host (auto or IP)',
    'MOTD (приветственное сообщение)': 'MOTD (Message of the Day)',
    'Размер команды PvP': 'PvP Team Size',
    'Таймаут ожидания людей (сек)': 'Human Fill Timeout (sec)',
    'Размер команды PvE': 'PvE Team Size',
    'Lockstep Tick (мс)': 'Lockstep Tick (ms)',
    'Валюта магазина': 'Store Currency',
    'Внешняя ссылка оплаты': 'External Checkout URL',
    'Пароль сервера (пусто = открытый)': 'Server Password (blank = open)',
    'Оставьте пустым для открытого входа': 'Leave empty for public access',
    'Маркер Интернет-маяка (DHT)': 'Internet Beacon Marker (DHT)',
    'Интернет-маяк P2P DHT включён': 'Internet P2P DHT Beacon enabled',
    'Режим доступа': 'Access Mode',
    '🔒 Защищён паролем': '🔒 Password Protected',
    '🔓 Открытый (публичный)': '🔓 Open (Public)',
    'Интернет-маяк P2P DHT': 'Internet P2P DHT Beacon',
    'Выключен': 'Disabled',
    'Экспертный JSON-редактор': 'Expert JSON Editor',
    'Сохранить JSON': 'Save JSON',

    // Logs & Audit
    'Живой лог сервера (server.log)': 'Live Server Log (server.log)',
    'Фильтр...': 'Filter...',
    'Авто 4с': 'Auto 4s',
    '(лог пуст)': '(log is empty)',
    'Журнал аудита действий администраторов': 'Administrator Audit Log',
    'Действие': 'Action',
    'Цель': 'Target',
    'Детали': 'Details',
    'Журнал аудита пока пуст': 'Audit log is empty',

    // System & Backups
    'Резервное копирование базы данных': 'Database Online Backup',
    'Создаёт согласованную онлайн-копию SQLite (': 'Creates a consistent online SQLite backup (',
    ') без остановки сервера и скачивает файл': ') without stopping the server and downloads',
    'на ваш компьютер.': 'to your computer.',
    '⛁ Скачать бэкап arena.db': '⛁ Download arena.db Backup',
    '↻ Проверить состояние': '↻ Check Health',
    'Технические сведения и быстрые эндпоинты': 'System Details & Quick Endpoints',
    'ОС / Платформа': 'OS / Platform',
    'Аптайм': 'Uptime',
    'Память процесса (RSS)': 'Process Memory (RSS)',
    'Размер SQLite (arena.db)': 'SQLite Size (arena.db)',
    'Наличие wad.pack рядом': 'Local wad.pack Available',
    'Плагины (Python)': 'Plugins (Python)',
    'Да (доступна пересборка)': 'Yes (rebuild available)',
    'Нет (работает runtime hot-overlay)': 'No (runtime hot-overlay active)',

    // Player Modal
    'Игрок #—': 'Player #—',
    '✕ Закрыть': '✕ Close',
    'Аккаунт и Бан': 'Account & Ban',
    'Ресурсы, VIP и Уровень': 'Resources, VIP & Level',
    'Полководцы (25)': 'Commanders (25)',
    'Отряды (317)': 'Units (317)',
    'Статистика и История': 'Stats & History',
    'Параметры аккаунта': 'Account Settings',
    'Отображаемый ник (Display Name)': 'Display Name',
    'Роль': 'Role',
    'Игрок (player)': 'Player (player)',
    'Модератор (moderator)': 'Moderator (moderator)',
    'Администратор (admin)': 'Administrator (admin)',
    'Заметки администратора': 'Admin Notes',
    'Сохранить параметры': 'Save Settings',
    'Сброс пароля': 'Password Reset',
    'Новый пароль (мин. 3 симв.)': 'New password (min 3 chars)',
    'Сменить пароль': 'Change Password',
    'Модерация (Бан / Кик / Профиль / Удаление)': 'Moderation (Ban / Kick / Profile / Delete)',
    'Аккаунт активен (бана нет)': 'Account active (not banned)',
    'Причина бана': 'Ban Reason',
    'Нарушение правил, читы, оскорбления...': 'Rule violation, cheating, harassment...',
    'Длительность (часов, 0 = навсегда)': 'Duration (hours, 0 = permanent)',
    '1ч': '1h',
    '24ч': '24h',
    '7д': '7d',
    'Навсегда': 'Permanent',
    'навсегда': 'permanent',
    'Забанить': 'Ban',
    'Разбанить': 'Unban',
    'Кикнуть с сервера': 'Kick from Server',
    'Обслуживание и опасные действия': 'Maintenance & Danger Zone',
    'Починить профиль': 'Heal Profile',
    'Сбросить прогресс': 'Reset Progress',
    'Удалить аккаунт навсегда': 'Delete Account Permanently',
    'Добавить / Списать ресурсы (поддерживаются отрицательные числа!)': 'Add / Subtract Resources (negative numbers supported!)',
    'Золото (+ / -)': 'Gold (+ / -)',
    'Серебро (+ / -)': 'Silver (+ / -)',
    'Своб. опыт (+ / -)': 'Free XP (+ / -)',
    'VIP дней (+ / -)': 'VIP Days (+ / -)',
    'Комментарий': 'Note',
    'Корректировка администратором': 'Admin adjustment',
    'Применить +/- изменение': 'Apply +/- Delta',
    'Установить точные значения и Уровень аккаунта': 'Set Exact Values & Account Level',
    'Точное Золото (=)': 'Exact Gold (=)',
    'Точное Серебро (=)': 'Exact Silver (=)',
    'Точный Своб. опыт (=)': 'Exact Free XP (=)',
    'VIP дней от сейчас (=)': 'VIP Days from now (=)',
    'оставить пустым': 'leave blank',
    'Уровень аккаунта (1 – 500)': 'Account Level (1 – 500)',
    'Ур. 1': 'Lv. 1',
    'Ур. 50': 'Lv. 50',
    'Ур. 100': 'Lv. 100',
    'Ур. 500': 'Lv. 500',
    'Установить точные значения': 'Set Exact Values',
    'Снять VIP': 'Clear VIP',
    'VIP статус': 'VIP Status',
    'Уровень': 'Level',
    'Полководец': 'Commander',
    'Фракция': 'Faction',
    'Тир (1–10)': 'Tier (1–10)',
    'Очки талантов': 'Talent Points',
    'Открыт': 'Owned',
    'Закрыт': 'Locked',
    'Поиск отряда...': 'Search unit...',
    'Все фракции': 'All Factions',
    'Все отряды': 'All Units',
    'Только открытые': 'Owned Only',
    'Только закрытые': 'Locked Only',
    'Открыть фракцию': 'Grant Faction',
    'Открыть ВСЕ 317 отрядов': 'Grant ALL 317 Units',
    'Отряд': 'Unit',
    'Боевая статистика и рейтинг (MMR)': 'Combat Stats & Rating (MMR)',
    'Боёв': 'Battles',
    'Побед': 'Wins',
    'Поражений': 'Losses',
    'Убийств': 'Kills',
    'Очков': 'Score',
    'Рейтинг MMR': 'MMR Rating',
    'Сохранить статистику': 'Save Stats',
    'Последние начисления и транзакции игрока': 'Recent Player Grants & Transactions',
    'История пуста': 'History is empty',

    // Create Account & Pack Inspector Modals
    'Создать новый аккаунт': 'Create New Account',
    'Логин *': 'Username *',
    'Пароль *': 'Password *',
    'минимум 3 символа': 'min 3 characters',
    'Никнейм': 'Display Name',
    'как логин': 'same as username',
    'Модератор': 'Moderator',
    'Администратор': 'Administrator',
    'Золото (пусто = старт.)': 'Gold (blank = default)',
    'Серебро (пусто = старт.)': 'Silver (blank = default)',
    'Free XP (пусто = старт.)': 'Free XP (blank = default)',
    'VIP дней (пусто = старт.)': 'VIP Days (blank = default)',
    'Отмена': 'Cancel',
    'Создать аккаунт': 'Create Account',
    'Содержимое .pack': '.pack Contents',
    'Внутренний путь файла': 'Internal File Path',
    'Архив пуст': 'Archive is empty',

    // Toasts & Prompts
    'Данные обновлены': 'Data refreshed',
    'Неверный ключ администратора': 'Invalid admin API key',
    'Введите текст объявления': 'Enter announcement text',
    'Экономика сохранена и применена на лету!': 'Economy saved & hot-applied!',
    'Магазин и курсы обмена сохранены и применены мгновенно!': 'Shop & conversion rates saved & applied!',
    'Промокод создан': 'Promo code created',
    'Пул боевых карт обновлён на лету!': 'Battle map pool updated live!',
    'Новость опубликована': 'News item published',
    'Новость удалена': 'News item deleted',
    'Настройки сервера сохранены!': 'Server settings saved!',
    'Клиентский скрипт twa_mod.lua сохранён!': 'Client script twa_mod.lua saved!',
    'Сначала выберите .pack файл': 'Select a .pack file first',
    'Раздача модов отключена': 'Mod distribution disabled',
    'Параметры аккаунта сохранены': 'Account settings saved',
    'Пароль успешно изменён (старые сессии сброшены)': 'Password updated (old sessions revoked)',
    'Игрок заблокирован и отключён от сервера': 'Player banned and disconnected',
    'Бан снят': 'Ban lifted',
    'Ресурсы обновлены (+/-)': 'Resources updated (+/-)',
    'Точные значения и уровень сохранены': 'Exact values and level saved',
    'VIP-статус снят': 'VIP status cleared',
    'Статистика и MMR сохранены': 'Stats and MMR saved',
    'Профиль проверен и восстановлен': 'Profile verified and healed',
    'Профиль сброшен к стартовому': 'Profile reset to starter defaults',
    'Отряды успешно выданы': 'Units granted successfully',
    'Выберите конкретную фракцию в фильтре слева': 'Select a specific faction in the filter on the left',
    'Открыть ВСЕ 317 отрядов этому игроку?': 'Grant ALL 317 units to this player?',
    'ВНИМАНИЕ! Полностью сбросить прогресс, отряды и ресурсы игрока к стартовым?': 'WARNING! Fully reset this player progress, units and resources to starter defaults?',
    'Запустить полную пересборку каталога из wad.pack? Это займёт ~10 секунд.': 'Run full catalog rebuild from wad.pack? This takes ~10 seconds.',
    'Пересборка из wad.pack...': 'Rebuilding from wad.pack...',
    'Базовый каталог успешно пересобран из wad.pack!': 'Base catalog rebuilt from wad.pack!',
    'wad.pack не найден рядом — hot-overlay работает без него': 'wad.pack not found nearby — runtime hot-overlay active',
    'Нарушение правил сервера': 'Server rule violation',
    'Отключён администратором': 'Disconnected by administrator',
    'Путь внутри .pack (напр. script\\my_mod.lua)': 'Path inside .pack (e.g. script\\my_mod.lua)',
    'Новый набор': 'New Bundle',
    'Хранение данных, ротация логов и автоочистка': 'Data Retention, Log Rotation & Auto-Cleanup',
    'Результаты боёв хранятся на диске в SQLite (0 байт в RAM). Значение': 'Battle results are stored on disk in SQLite (0 bytes in RAM). Value',
    'отключает лимит для выбранного параметра; избранные реплеи никогда не удаляются.': 'disables the limit for that setting; favourite replays are never deleted.',
    'Автоочистка включена': 'Auto-cleanup enabled',
    'Интервал очистки (мин)': 'Cleanup interval (min)',
    'Макс. размер server.log (МБ)': 'Max server.log size (MB)',
    'Архивов лога (шт.)': 'Log archive backups (count)',
    'Результаты боёв (дней, 0=всегда)': 'Battle results (days, 0=forever)',
    'История реплеев (дней, 0=всегда)': 'Replay history (days, 0=forever)',
    'Макс. реплеев на игрока (0=∞)': 'Max replays per player (0=∞)',
    'Сессии входа (дней, 0=всегда)': 'Login sessions (days, 0=forever)',
    'Макс. сессий на игрока (0=∞)': 'Max sessions per player (0=∞)',
    'Журнал аудита (дней, 0=всегда)': 'Admin audit log (days, 0=forever)',
    'Сохранить настройки очистки': 'Save Retention Settings',
    'Очистить сейчас': 'Clean Up Now',
    'Очистить + сжать БД (VACUUM)': 'Clean Up + Compact DB (VACUUM)',
    'База данных (arena.db)': 'Database (arena.db)',
    'Логи сервера (server.log)': 'Server logs (server.log)',
    'Хранилище профилей (s3_storage)': 'Profile storage (s3_storage)',
    'Результаты боёв (SQLite)': 'Battle results (SQLite)',
    'История реплеев (SQLite)': 'Replay history (SQLite)',
    'Сессии входа (SQLite)': 'Login sessions (SQLite)',
    'Записи аудита / IP-баны': 'Audit entries / IP bans',
    'Автоочистка ещё не запускалась в этой сессии.': 'Auto-cleanup has not run yet in this session.',
    'Настройки хранения и автоочистки сохранены!': 'Retention & auto-cleanup settings saved!',
  };

  const REGEX_RULES = [
    [/^Тир ([IVX]+)$/, 'Tier $1'],
    [/^Уровень (\d+)$/, 'Level $1'],
    [/^Роль: (.+)$/, 'Role: $1'],
    [/^Бой #(.+)$/, 'Battle #$1'],
    [/^(\d+) игр\.$/, '$1 pl.'],
    [/^(\d+) из (\d+)$/, '$1 of $2'],
    [/^Забанено: (\d+)$/, 'Banned: $1'],
    [/^В очереди: (\d+)$/, 'In queue: $1'],
    [/^Всего боёв: (.+)$/, 'Total battles: $1'],
    [/^Оплат: (\d+) • Промо: (\d+)$/, 'Paid: $1 • Promos: $2'],
    [/^Лобби: (\d+) • Голос: (\d+)$/, 'Lobbies: $1 • Voice: $2'],
    [/^Хуки: (.*)$/, 'Hooks: $1'],
    [/^Записей профиля: (\d+) • Создан: (.+)$/, 'Profile records: $1 • Created: $2'],
    [/^Архив: (.+)$/, 'Archive: $1'],
    [/^(\d+(?:\.\d+)?) ч\.?$/, '$1 h'],
    [/^(\d+)д (\d+)ч (\d+)м$/, '$1d $2h $3m'],
    [/^(\d+)ч (\d+)м$/, '$1h $2m'],
    [/^([\d.,]+) КБ$/, '$1 KB'],
    [/^([\d.,]+) МБ$/, '$1 MB'],
    [/^(\d+) Б$/, '$1 B'],
    [/^Забанен(.*)$/, 'Banned$1'],
    [/^до (.+)$/, 'until $1'],
    [/^Объявление отправлено! Доставлено сессиям: (\d+)$/, 'Broadcast sent! Delivered to sessions: $1'],
    [/^Игрок #(\d+) разбанен$/, 'Player #$1 unbanned'],
    [/^Игрок #(\d+) отключён$/, 'Player #$1 kicked'],
    [/^Игрок (.+) забанен$/, 'Player $1 banned'],
    [/^Аккаунт (.+) удалён навсегда$/, 'Account $1 permanently deleted'],
    [/^Аккаунт (.+) \(#(\d+)\) создан!$/, 'Account $1 (#$2) created!'],
    [/^Кик выполнен \(сессий XMPP: (\d+), токенов: (\d+)\)$/, 'Kick complete (XMPP sessions: $1, tokens: $2)'],
    [/^Полководец (.+) обновлён$/, 'Commander $1 updated'],
    [/^Отряд (.+) обновлён$/, 'Unit $1 updated'],
    [/^Промокод (.+) удалён$/, 'Promo code $1 deleted'],
    [/^Мод (.+) загружен!$/, 'Mod $1 uploaded!'],
    [/^Мод (.+) удалён$/, 'Mod $1 deleted'],
    [/^Мод (.+): включён$/, 'Mod $1: enabled'],
    [/^Мод (.+): выключен$/, 'Mod $1: disabled'],
    [/^PFH5 мод (.+) собран \((\d+) файлов\)!$/, 'Mod $1 built ($2 files)!'],
    [/^Плагин (.+)\.py сохранён и перезагружен!$/, 'Plugin $1.py saved and reloaded!'],
    [/^Плагин (.+) перезагружен$/, 'Plugin $1 reloaded'],
    [/^Плагин (.+)\.py удалён$/, 'Plugin $1.py deleted'],
    [/^Плагин (.+): включён$/, 'Plugin $1: enabled'],
    [/^Плагин (.+): выключен$/, 'Plugin $1: disabled'],
    [/^(.+)\.json сохранён и применён!$/, '$1.json saved and applied!'],
    [/^Бэкап (.+) скачан!$/, 'Backup $1 downloaded!'],
    [/^Ошибка JSON: (.+)$/, 'JSON error: $1'],
    [/^Причина бана для (.+) \(#(\d+)\):$/, 'Ban reason for $1 (#$2):'],
    [/^УДАЛИТЬ аккаунт (.+) \(#(\d+)\) НАВСЕГДА\? Это действие необратимо!$/, 'DELETE account $1 (#$2) PERMANENTLY? This cannot be undone!'],
    [/^Удалить мод (.+) с сервера\?$/, 'Delete mod $1 from server?'],
    [/^Удалить плагин (.+)\.py\?$/, 'Delete plugin $1.py?'],
    [/^Выбран файл: (.+) \((.+)\)$/, 'Selected file: $1 ($2)'],
    [/^(.+) • Файлов: (\d+) • Размер: (.+)$/, '$1 • Files: $2 • Size: $3'],
    [/^Вкл \((\d+) DHT узлов • LAN: ВКЛ\)$/, 'On ($1 DHT nodes • LAN: ON)'],
    [/^Вкл \((\d+) DHT узлов • LAN: выкл\)$/, 'On ($1 DHT nodes • LAN: off)'],
    [/^Очистка завершена! Удалено записей: (\d+)$/, 'Cleanup finished! Records removed: $1'],
    [/^([\d.]+) КБ \((\d+) файл\.\)$/, '$1 KB ($2 file(s))'],
    [/^Последняя очистка: (.+) • удалено записей: (\d+) \(сессии: (\d+), реплеи: (\d+), бои: (\d+), аудит: (\d+), IP: (\d+)\)( • VACUUM выполнен)?$/, 'Last cleanup: $1 • removed: $2 (sessions: $3, replays: $4, battles: $5, audit: $6, IP: $7)$8'],
  ];

  const origText = new WeakMap();
  const origAttr = new WeakMap();
  let lang = 'ru';
  let applying = false;

  function initLang() {
    const qp = new URLSearchParams(window.location.search).get('lang');
    const saved = localStorage.getItem('twa_ui_lang');
    const chosen = (qp || saved || 'ru').toLowerCase();
    lang = chosen === 'en' ? 'en' : 'ru';
    localStorage.setItem('twa_ui_lang', lang);
    document.documentElement.lang = lang;
  }

  function translateText(raw) {
    if (lang !== 'en' || !raw) return raw;
    const trimmed = raw.trim();
    if (!trimmed || !/[А-Яа-яЁё]/.test(trimmed)) return raw;
    const lead = raw.match(/^\s*/)[0];
    const trail = raw.match(/\s*$/)[0];
    if (EXACT[trimmed]) return lead + EXACT[trimmed] + trail;
    const norm = trimmed.replace(/\s+/g, ' ');
    if (EXACT[norm]) return lead + EXACT[norm] + trail;
    for (const [rx, rep] of REGEX_RULES) {
      if (rx.test(norm)) return lead + norm.replace(rx, rep) + trail;
    }
    return raw;
  }

  function processNode(root) {
    if (!root) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const parent = node.parentElement;
      if (!parent || parent.tagName === 'SCRIPT' || parent.tagName === 'STYLE' || parent.tagName === 'TEXTAREA') continue;
      if (parent.closest && parent.closest('.code-editor, #serverLogBox, #plgConsole')) continue;
      const cur = node.nodeValue || '';
      if (!origText.has(node)) {
        if (/[А-Яа-яЁё]/.test(cur)) origText.set(node, cur);
      } else if (lang === 'en' && /[А-Яа-яЁё]/.test(cur)) {
        // Dynamic JS rewrote Russian text into an existing node -> refresh cached Russian baseline
        origText.set(node, cur);
      }
      if (origText.has(node)) {
        const baseRu = origText.get(node);
        const target = lang === 'en' ? translateText(baseRu) : baseRu;
        if (node.nodeValue !== target) node.nodeValue = target;
      }
    }

    const els = root.querySelectorAll ? root.querySelectorAll('[placeholder], [title]') : [];
    for (const el of els) {
      let map = origAttr.get(el);
      if (!map) {
        map = {};
        origAttr.set(el, map);
      }
      for (const attr of ['placeholder', 'title']) {
        if (!el.hasAttribute(attr)) continue;
        const val = el.getAttribute(attr) || '';
        if (!(attr in map) && /[А-Яа-яЁё]/.test(val)) map[attr] = val;
        if (attr in map) {
          const baseRu = map[attr];
          const target = lang === 'en' ? translateText(baseRu) : baseRu;
          if (val !== target) el.setAttribute(attr, target);
        }
      }
    }
  }

  function updateToggleButtons() {
    document.querySelectorAll('.lang-pill-btn').forEach((btn) => {
      const bLang = btn.getAttribute('data-lang');
      btn.classList.toggle('active', bLang === lang);
    });
  }

  function applyDom(target = document.body) {
    if (!target) return;
    applying = true;
    try {
      processNode(target);
      updateToggleButtons();
    } finally {
      applying = false;
    }
  }

  function setLang(next) {
    const clean = String(next || 'ru').toLowerCase() === 'en' ? 'en' : 'ru';
    lang = clean;
    localStorage.setItem('twa_ui_lang', lang);
    document.documentElement.lang = lang;
    applyDom(document.body);
    window.dispatchEvent(new CustomEvent('twa:lang', { detail: { lang } }));
  }

  // Wrap confirm/prompt cleanly so native popups also match selected UI language
  const _origConfirm = window.confirm.bind(window);
  const _origPrompt = window.prompt.bind(window);
  window.confirm = (msg) => _origConfirm(translateText(String(msg ?? '')));
  window.prompt = (msg, defVal) => _origPrompt(translateText(String(msg ?? '')), defVal !== undefined ? translateText(String(defVal)) : undefined);

  initLang();

  window.TWA_I18N = {
    getLang: () => lang,
    setLang,
    tr: translateText,
    applyDom,
  };

  document.addEventListener('DOMContentLoaded', () => {
    applyDom(document.body);
    const obs = new MutationObserver((mutations) => {
      if (applying || lang !== 'en') return;
      applying = true;
      try {
        for (const m of mutations) {
          if (m.type === 'childList') {
            for (const n of m.addedNodes) {
              if (n.nodeType === 1) processNode(n);
              else if (n.nodeType === 3 && n.parentElement) processNode(n.parentElement);
            }
          } else if (m.type === 'characterData' && m.target && m.target.parentElement) {
            processNode(m.target.parentElement);
          }
        }
      } finally {
        applying = false;
      }
    });
    obs.observe(document.body, { childList: true, subtree: true, characterData: true });
  });
})();

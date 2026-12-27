# Панели управления (`/admin2` и `/admin`), Монетизация и Вебхуки

Сервер включает **две веб-панели управления** (под единым ключом `monetization.admin_api_key`), встроенный веб-магазин (`/shop`), промокоды и готовые платёжные шлюзы. Все действия администраторов фиксируются в таблице `admin_audit_log`, а все начисления и оплаты — в таблице `donations`.

---

## 1. Первичная настройка безопасности

Скрипты `deploy/install_linux.sh`, `deploy/install_windows.bat` и `deploy/init_keys.py` автоматически создают `server/server_config.json` из примера и генерируют длинные случайные ключи:

```json
"monetization": {
  "admin_panel_enabled": true,
  "admin_api_key": "twa_adm_9f82c1...ваш_секрет",
  "webhook_secret": "twa_wh_4b10e7...ваш_секрет",
  "freekassa_merchant_id": "",
  "freekassa_secret2": "",
  "external_checkout_url": "https://t.me/YourArenaDonateBot",
  "store_currency": "RUB"
}
```

---

## 2. Control Center v2 (`/admin2`, `/control`, `/panel`) — Главная Pro-админка

Откройте **`http://<IP_СЕРВЕРА>:8000/admin2`** и введите `admin_api_key`:

1. **Дашборд** — живые KPI (онлайн, аккаунты, бои, лобби, голос, VIP, баны, моды, плагины, доход, RAM, размер БД), кик онлайн-игроков и **XMPP Broadcast** объявлений в игровой чат.
2. **Аккаунты и игроки** — создание аккаунтов, поиск/фильтры (`Онлайн`/`VIP`/`Баны`/`Персонал`) и **Инспектор игрока** из 5 вкладок:
   - *Аккаунт и Бан*: смена ника/роли (`player`/`vip`/`moderator`/`admin`), заметки, сброс пароля, постоянный или временный бан (на N часов с причиной и авто-киком), разбан, кик, починка/сброс профиля, полное удаление аккаунта.
   - *Ресурсы, VIP и Уровень*: добавление **и списание** (`+/-`) Золота, Серебра, Free XP, VIP-дней, установка точных значений (`=`), снятие VIP и смена **уровня аккаунта `1–500`**.
   - *Полководцы (25)*: выдача/отзыв, установка **Тира `I–X`**, **Очков талантов** и **Commander XP**.
   - *Отряды (317)*: фильтр по фракциям, выдача/отзыв, редактирование **Unit XP**, массовое открытие фракции или всех отрядов.
   - *Статистика и История*: редактирование `Бои`/`Победы`/`Поражения`/`Убийства`/`Очки`/`MMR` и история начислений.
3. **Экономика Тиров I–X** — слайдер множителя цен, стартовый капитал, награды за бой и полная таблица Тиров I–X с мгновенным hot-overlay применением.
4. **Магазин, VIP, Промо** — визуальные редакторы VIP-пакетов, наборов, курсов обмена, витрины `FEATURED`, донат-товаров `/shop`, промокодов и история транзакций.
5. **Моды и Контент** — загрузка `.pack`, онлайн-инспектор `PFH4`/`PFH5`, конструктор `PFH5 Mod Builder`, пул боевых карт (`maps.json`) и новости (`/news`).
6. **Плагины и Скрипты** — встроенная IDE серверных Python-плагинов (с hot-reload, шаблонами и консолью) и редактор клиентского `twa_mod.lua`.
7. **Настройки сервера**, **Логи и Аудит** (`server.log` + `admin_audit_log`), **Система и Бэкапы** (онлайн-скачивание `arena.db`).

> Классическая компактная панель монетизации остаётся доступной по адресу **`/admin`** (в её шапке есть кнопка перехода в `/admin2`).

---

## 3. Встроенный веб-магазин (`/shop`) и промокоды

Откройте **`http://<IP_СЕРВЕРА>:8000/shop`** (также открывается кнопкой **«Магазин / Донат»** в лаунчере).
- Показывает все товары из `shop_config.json -> donation_products`.
- Кнопка **«Купить»** переводит игрока на `monetization.external_checkout_url?product_id=<id>` (Telegram-бот, платёжная форма, Boosty и т.д.).
- Активация промокодов доступна внизу `/shop` и в лаунчере (каждый аккаунт может активировать конкретный промокод 1 раз).

---

## 4. Автоматический приём донатов (Webhooks)

Все вебхуки **идемпотентны по `tx_id`** — повторное уведомление платёжной системы никогда не начислит золото дважды.

### А. Универсальный HMAC-SHA256 Webhook (`POST /api/webhooks/donate`)
Подходит для Telegram-ботов (Stars / СБП / CryptoBot), Discord-ботов, Stripe, Boosty и собственных сайтов.
- Заголовок: `X-Webhook-Signature: sha256=<HMAC_SHA256(webhook_secret, raw_body)>` (или `X-Webhook-Secret: <webhook_secret>`).
- Пример на Python:
```python
import hashlib, hmac, json, urllib.request

SERVER = "http://YOUR_SERVER_IP:8000"
SECRET = "twa_wh_ваш_webhook_secret"

payload = json.dumps({
    "tx_id": "tg_order_98765",
    "username": "LegatusOne",      # username или user_id (напр. 10001)
    "product_id": "gold_5000",     # либо напрямую gold/silver/free_xp/vip_days
    "provider": "telegram_bot",
    "amount_money": 990,
    "currency": "RUB",
    "note": "Оплата СБП в Telegram"
}).encode("utf-8")

sig = hmac.new(SECRET.encode("utf-8"), payload, hashlib.sha256).hexdigest()
req = urllib.request.Request(
    f"{SERVER}/api/webhooks/donate",
    data=payload,
    headers={"Content-Type": "application/json", "X-Webhook-Signature": f"sha256={sig}"},
    method="POST",
)
print(urllib.request.urlopen(req, timeout=10).read().decode("utf-8"))
```

### Б. ЮKassa (`POST /api/webhooks/yookassa?secret=ВАШ_WEBHOOK_SECRET`)
Включите в личном кабинете ЮKassa событие `payment.succeeded` и передавайте в `metadata` поля `"username"` и `"product_id"`.

### В. FreeKassa (`POST /api/webhooks/freekassa`)
Заполните `freekassa_merchant_id` и `freekassa_secret2` в `server_config.json`, передавайте `us_user` и `us_product` — сервер проверит MD5-подпись и вернёт `YES`.

---

## 5. Примеры Admin REST API (`curl`)

```bash
# Сводка дашборда v2
curl -H "X-Admin-Key: ВАШ_КЛЮЧ" http://127.0.0.1:8000/api/admin2/dashboard

# Списать 500 золота, выдать 100 000 серебра и выставить 50-й уровень игроку #10001
curl -X POST http://127.0.0.1:8000/api/admin2/players/10001/update \
  -H "X-Admin-Key: ВАШ_КЛЮЧ" -H "Content-Type: application/json" \
  -d '{"delta_gold":-500,"delta_silver":100000,"player_level":50}'

# Забанить игрока #10002 на 24 часа с авто-киком
curl -X POST http://127.0.0.1:8000/api/admin2/players/10002/ban \
  -H "X-Admin-Key: ВАШ_КЛЮЧ" -H "Content-Type: application/json" \
  -d '{"reason":"Оскорбления в чате","duration_hours":24}'
```

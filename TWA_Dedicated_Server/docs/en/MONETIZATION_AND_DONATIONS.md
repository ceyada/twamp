# Monetization, Web Store & Donation Webhooks

> **Language:** [🇷🇺 Русский](../MONETIZATION_AND_DONATIONS.md) | **🇬🇧 English**

The server ships with a complete, ready-to-monetize pipeline: built-in bilingual RU/EN Web Store (`/shop`), Promo Codes, Admin panels (`/admin` and `/admin2`), idempotent transaction auditing, and payment gateway webhooks.

---

## 1. Security Setup

Generate strong random keys automatically:
```bash
python deploy/init_keys.py
```
Or set `TWA_ADMIN_KEY` and `TWA_WEBHOOK_SECRET` in `deploy/.env` / `server/server_config.json`. Never commit `server/server_config.json` or `deploy/.env` to Git.

---

## 2. Built-in Web Store (`/shop`) & Promo Codes

- Players can open `http://<SERVER_IP>:8000/shop` (or click **★ Web Store** inside `TWA_Launcher.exe`).
- Products are loaded live from `server/shop_config.json` -> `donation_products`.
- Set `monetization.external_checkout_url` in `server_config.json` to your payment checkout page / Telegram bot / Discord store; clicking **Buy** opens `<external_checkout_url>?product_id=<product_id>`.
- **Promo Codes:** Create codes in `/admin2` -> **Shop, VIP & Promos** (granting any mix of Gold, Silver, Free XP, and VIP days with usage limits). Players redeem them in `/shop` or directly in `TWA_Launcher.exe`.

---

## 3. Universal Payment Webhook (`POST /api/webhooks/donate`)

Works with Stripe, PayPal, Patreon, Boosty, DonationAlerts, Discord bots, Telegram bots, or your own website. All transactions are **idempotent by `tx_id`** (retrying the same `tx_id` never double-credits a player).

### Authentication
Provide **either**:
- `X-Webhook-Signature: sha256=<hex HMAC-SHA256(webhook_secret, raw_request_body)>` (recommended), **or**
- `X-Webhook-Secret: <webhook_secret>`

### Example Python Caller (HMAC-SHA256)
```python
import hashlib, hmac, json, urllib.request

SECRET = "your_webhook_secret"
payload = json.dumps({
    "tx_id": "order_2026_0001",
    "user": "PlayerName",          # username or numeric user_id
    "product_id": "gold_5000",     # auto-fills rewards from shop_config.json
    "provider": "stripe_bot",
    "note": "Web store order #1"
}).encode("utf-8")

sig = hmac.new(SECRET.encode(), payload, hashlib.sha256).hexdigest()
req = urllib.request.Request(
    "https://your-domain.com/api/webhooks/donate",
    data=payload,
    headers={
        "Content-Type": "application/json",
        "X-Webhook-Signature": f"sha256={sig}",
    },
    method="POST",
)
print(urllib.request.urlopen(req).read().decode())
```
You can also specify custom `"gold"`, `"silver"`, `"free_xp"`, `"vip_days"`, `"amount_money"`, and `"currency"` directly instead of `product_id`.

---

## 4. Built-in YooKassa & FreeKassa Webhooks

- **YooKassa:** Point HTTP notifications to `POST /api/webhooks/yookassa?secret=<webhook_secret>`. Put `user` and `product_id` in payment `metadata`.
- **FreeKassa SCI:** Set `freekassa_merchant_id` and `freekassa_secret2` in `server_config.json`, point notifications to `POST /api/webhooks/freekassa`, and pass `us_user` + `us_product` (or order ID `<user>__<product_id>__<nonce>`). The server verifies the MD5 signature and returns `YES`.

"""
Monetization, Donation Webhooks, Promo Codes, Web Store & Protected Web Admin Panel
(`server/handlers/monetization_handler.py`)

Endpoints:
  - Public Store & Promo:
      GET  /shop, /store              -> Built-in Roman dark-gold Web Store & Promo Redeemer
      GET  /api/store/catalog         -> JSON catalog of donation products, VIP packages & bundles
      POST /api/promo/redeem          -> Player promo code redemption (session_token or login+password)
  - Payment Gateway Webhooks (Idempotent by `tx_id`):
      POST /api/webhooks/donate       -> Universal HMAC-SHA256 / Secret webhook (Telegram/Discord bots, Stripe, Boosty, DonationAlerts, custom site)
      POST /api/webhooks/yookassa     -> YooKassa `payment.succeeded` webhook
      POST /api/webhooks/freekassa    -> FreeKassa SCI MD5-signed webhook (responds `YES`)
  - Protected Server Admin API (`X-Admin-Key` header):
      GET  /admin                     -> Built-in dark-gold Single-Page Admin Panel (zero external CDNs!)
      GET  /api/admin/overview        -> Server summary, online players, revenue, VIP & promo stats
      GET  /api/admin/players         -> Searchable player table with balances & VIP status
      POST /api/admin/grant           -> Grant Gold / Silver / Free XP / VIP days to any player
      GET  /api/admin/promos          -> List all promo codes
      POST /api/admin/promos          -> Create / update promo code
      DELETE /api/admin/promos/{code} -> Delete promo code
      GET  /api/admin/donations       -> Transaction & grant audit log
      GET  /api/admin/config          -> Read `server_config.json` & `shop_config.json`
      POST /api/admin/config          -> Hot-save `server_config.json` or `shop_config.json`
"""

import hashlib
import hmac
import json
import logging
import os
import time
from typing import Any
from aiohttp import web

from server.config import SERVER_CONFIG_PATH, load_server_config
from server.db.database import db
from server.handlers.auth_handler import read_json_body
from server.shop_runtime import load_shop_config, save_shop_config

logger = logging.getLogger("twa.monetization")


def _mon_cfg() -> dict[str, Any]:
    return load_server_config().get("monetization") or {}


def _check_admin_auth(request: web.Request) -> web.Response | None:
    from server.security import check_ip_rate_limit, get_client_ip, ip_guard, make_rate_limit_response

    rl_err = check_ip_rate_limit(request)
    if rl_err is not None:
        return rl_err

    mcfg = _mon_cfg()
    if not mcfg.get("admin_panel_enabled", True):
        return web.json_response({"status": "error", "message": "Admin panel disabled in server_config.json"}, status=403)
    expected = str(mcfg.get("admin_api_key") or "").strip()
    if not expected:
        return web.json_response({"status": "error", "message": "admin_api_key is not configured"}, status=403)

    supplied = (request.headers.get("X-Admin-Key") or "").strip()
    if not supplied:
        auth_h = (request.headers.get("Authorization") or "").strip()
        if auth_h.lower().startswith("bearer "):
            supplied = auth_h[7:].strip()
    if not supplied:
        supplied = (request.query.get("key") or "").strip()

    if not supplied or not hmac.compare_digest(supplied, expected):
        attempts_remaining = None
        if supplied:
            st = ip_guard.record_failure(get_client_ip(request))
            if st["blocked"]:
                return make_rate_limit_response(st["retry_after"], st["strike_level"])
            attempts_remaining = st["attempts_remaining"]
        payload = {"status": "error", "message": "Invalid or missing X-Admin-Key"}
        if attempts_remaining is not None:
            payload["attempts_remaining"] = attempts_remaining
        return web.json_response(payload, status=401)

    ip_guard.record_success(get_client_ip(request))
    return None


def _lookup_donation_product(product_id: str) -> dict[str, Any] | None:
    pid = str(product_id or "").strip()
    if not pid:
        return None
    for prod in load_shop_config().get("donation_products", []):
        if str(prod.get("product_id")) == pid:
            return prod
    return None


# ------------------------------------------------------------------
# Public Store & Promo Endpoints
# ------------------------------------------------------------------
async def handle_store_catalog(request: web.Request) -> web.Response:
    cfg = load_server_config()
    scfg = load_shop_config()
    mcfg = cfg.get("monetization") or {}
    return web.json_response(
        {
            "status": "ok",
            "server_name": cfg.get("server_name", "Total War: Arena Server"),
            "store_currency": mcfg.get("store_currency", "RUB"),
            "external_checkout_url": mcfg.get("external_checkout_url", ""),
            "vip_reward_multiplier": cfg.get("vip_reward_multiplier", 1.5),
            "donation_products": scfg.get("donation_products", []),
            "vip_packages": scfg.get("vip_packages", []),
            "shop_bundles": scfg.get("shop_bundles", []),
            "conversion_rates": scfg.get("conversion_rates", {}),
        }
    )


async def handle_api_promo_redeem(request: web.Request) -> web.Response:
    body = await read_json_body(request)
    code = str(body.get("code") or body.get("promo_code") or "").strip()
    if not code:
        return web.json_response({"status": "error", "message": "Введите промокод."}, status=400)

    # Authenticate via session_token (Launcher) OR username + password (Web Store)
    user = None
    tok = (
        body.get("session_token")
        or body.get("token")
        or request.headers.get("Authorization")
        or request.headers.get("X-Session-Token")
    )
    if tok:
        user = db.resolve_token(str(tok))

    if not user and body.get("username") and body.get("password"):
        try:
            user = db.login_account(str(body["username"]), str(body["password"]))
        except ValueError as ex:
            return web.json_response({"status": "error", "message": str(ex)}, status=401)

    if not user:
        return web.json_response(
            {"status": "error", "message": "Требуется авторизация (session_token или username + password)."},
            status=401,
        )

    try:
        res = db.redeem_promo_code(int(user["user_id"]), code)
        logger.info(f"[PROMO] uid={user['user_id']} redeemed {res['code']} -> {res['granted']}")
        return web.json_response({"status": "ok", **res})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


# ------------------------------------------------------------------
# Payment Gateway Webhooks (Generic HMAC, YooKassa, FreeKassa)
# ------------------------------------------------------------------
async def handle_webhook_donate(request: web.Request) -> web.Response:
    """
    Universal payment webhook (`POST /api/webhooks/donate`):
      Security: either
        - `X-Webhook-Signature: <hex HMAC-SHA256(webhook_secret, raw_body)>` (supports `sha256=<hex>`)
        - OR `X-Webhook-Secret: <webhook_secret>`
      Body JSON:
        {
          "tx_id": "order_12345",
          "user": "PlayerName or 10001",   // also accepts `user_id` or `username`
          "product_id": "gold_5000",       // optional: auto-fills gold/silver/free_xp/vip_days from shop_config.json
          "gold": 0, "silver": 0, "free_xp": 0, "vip_days": 0,
          "amount_money": 990, "currency": "RUB",
          "provider": "telegram_bot", "note": "Order #12345"
        }
    """
    mcfg = _mon_cfg()
    secret = str(mcfg.get("webhook_secret") or "").strip()
    if not secret:
        return web.json_response({"status": "error", "message": "webhook_secret not configured"}, status=403)

    raw_body = request.get("_raw_body")
    if raw_body is None:
        raw_body = await request.read()

    sig_hdr = (request.headers.get("X-Webhook-Signature") or "").strip()
    sec_hdr = (request.headers.get("X-Webhook-Secret") or request.query.get("secret") or "").strip()

    authorized = False
    if sig_hdr:
        clean_sig = sig_hdr.split("=", 1)[-1].strip().lower()
        expected_sig = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest().lower()
        authorized = hmac.compare_digest(clean_sig, expected_sig)
    elif sec_hdr:
        authorized = hmac.compare_digest(sec_hdr, secret)

    if not authorized:
        logger.warning("[WEBHOOK/DONATE] Rejected unauthorized request")
        return web.json_response({"status": "error", "message": "Invalid webhook signature or secret"}, status=401)

    body = await read_json_body(request)
    ident = body.get("user_id") or body.get("username") or body.get("user") or body.get("account")
    acc = db.find_user_by_identifier(ident)
    if not acc:
        return web.json_response({"status": "error", "message": f"Player not found: {ident}"}, status=404)

    product_id = str(body.get("product_id") or "").strip()
    prod = _lookup_donation_product(product_id) if product_id else None

    gold = int(body.get("gold") if "gold" in body else (prod.get("gold", 0) if prod else 0))
    silver = int(body.get("silver") if "silver" in body else (prod.get("silver", 0) if prod else 0))
    free_xp = int(body.get("free_xp") if "free_xp" in body else (prod.get("free_xp", 0) if prod else 0))
    vip_days = int(body.get("vip_days") if "vip_days" in body else (prod.get("vip_days", 0) if prod else 0))
    amount_money = float(body.get("amount_money") if "amount_money" in body else (prod.get("price", 0) if prod else 0))
    currency = str(body.get("currency") or (prod.get("currency") if prod else mcfg.get("store_currency", "RUB")))
    provider = str(body.get("provider") or "webhook")
    tx_id = str(body.get("tx_id") or "").strip() or None
    note = str(body.get("note") or (prod.get("title") if prod else ""))

    res = db.grant_player_rewards(
        user_id=int(acc["user_id"]),
        gold=gold,
        silver=silver,
        free_xp=free_xp,
        vip_days=vip_days,
        provider=provider,
        tx_id=tx_id,
        product_id=product_id,
        amount_money=amount_money,
        currency=currency,
        note=note,
    )
    logger.info(f"[WEBHOOK/DONATE] tx={res['tx_id']} uid={acc['user_id']} granted={res['granted']} dup={res['already_processed']}")
    return web.json_response({"status": "ok", **res})


async def handle_webhook_yookassa(request: web.Request) -> web.Response:
    """
    YooKassa HTTP notification endpoint (`POST /api/webhooks/yookassa?secret=<webhook_secret>`).
    Expects standard YooKassa JSON `{"event": "payment.succeeded", "object": {"id": "...", "amount": {"value": "990.00", "currency": "RUB"}, "metadata": {"user": "10001", "product_id": "gold_5000"}}}`.
    """
    mcfg = _mon_cfg()
    secret = str(mcfg.get("webhook_secret") or "").strip()
    supplied = (request.query.get("secret") or request.headers.get("X-Webhook-Secret") or "").strip()
    if not secret or not supplied or not hmac.compare_digest(supplied, secret):
        return web.json_response({"status": "error", "message": "Invalid secret"}, status=401)

    body = await read_json_body(request)
    event = str(body.get("event") or "")
    if event != "payment.succeeded":
        return web.json_response({"status": "ignored", "event": event})

    obj = body.get("object") or {}
    tx_id = f"yk_{obj.get('id') or int(time.time())}"
    meta = obj.get("metadata") or {}
    ident = meta.get("user_id") or meta.get("username") or meta.get("user")
    acc = db.find_user_by_identifier(ident)
    if not acc:
        return web.json_response({"status": "error", "message": f"Player not found: {ident}"}, status=404)

    product_id = str(meta.get("product_id") or "")
    prod = _lookup_donation_product(product_id)
    if not prod and not any(k in meta for k in ("gold", "silver", "free_xp", "vip_days")):
        return web.json_response({"status": "error", "message": f"Unknown product_id: {product_id}"}, status=400)

    amt_obj = obj.get("amount") or {}
    amount_val = float(amt_obj.get("value") or (prod.get("price", 0) if prod else 0))
    currency = str(amt_obj.get("currency") or "RUB")

    res = db.grant_player_rewards(
        user_id=int(acc["user_id"]),
        gold=int(meta.get("gold", prod.get("gold", 0) if prod else 0)),
        silver=int(meta.get("silver", prod.get("silver", 0) if prod else 0)),
        free_xp=int(meta.get("free_xp", prod.get("free_xp", 0) if prod else 0)),
        vip_days=int(meta.get("vip_days", prod.get("vip_days", 0) if prod else 0)),
        provider="yookassa",
        tx_id=tx_id,
        product_id=product_id,
        amount_money=amount_val,
        currency=currency,
        note=prod.get("title", "YooKassa payment") if prod else "YooKassa payment",
    )
    logger.info(f"[YOOKASSA] tx={tx_id} uid={acc['user_id']} granted={res['granted']}")
    return web.json_response({"status": "ok", **res})


async def handle_webhook_freekassa(request: web.Request) -> web.Response:
    """
    FreeKassa SCI notification endpoint (`POST /api/webhooks/freekassa`).
    Verifies MD5(`MERCHANT_ID:AMOUNT:SECRET_2:MERCHANT_ORDER_ID`) and responds with plain text `YES`.
    Pass `us_user=<username_or_id>` and `us_product=<product_id>` (or encode order ID as `<user>__<product_id>__<nonce>`).
    """
    mcfg = _mon_cfg()
    merch_id = str(mcfg.get("freekassa_merchant_id") or "").strip()
    secret2 = str(mcfg.get("freekassa_secret2") or "").strip()
    if not merch_id or not secret2:
        return web.Response(text="freekassa not configured", status=403)

    if request.content_type == "application/json":
        data = await read_json_body(request)
    else:
        raw = request.get("_raw_body")
        if raw is None:
            raw = await request.read()
        from urllib.parse import parse_qs

        parsed = parse_qs(raw.decode("utf-8", errors="ignore"))
        data = {k: v[0] for k, v in parsed.items()}
        if not data:
            data = dict(request.query)

    in_merch = str(data.get("MERCHANT_ID") or "")
    amount = str(data.get("AMOUNT") or "")
    order_id = str(data.get("MERCHANT_ORDER_ID") or "")
    sign = str(data.get("SIGN") or "").lower()
    expected = hashlib.md5(f"{merch_id}:{amount}:{secret2}:{order_id}".encode("utf-8")).hexdigest().lower()

    if in_merch != merch_id or not hmac.compare_digest(sign, expected):
        logger.warning(f"[FREEKASSA] Invalid signature for order={order_id}")
        return web.Response(text="wrong sign", status=401)

    user_ident = str(data.get("us_user") or "").strip()
    product_id = str(data.get("us_product") or "").strip()
    if (not user_ident or not product_id) and "__" in order_id:
        parts = order_id.split("__")
        if len(parts) >= 2:
            user_ident = user_ident or parts[0]
            product_id = product_id or parts[1]

    acc = db.find_user_by_identifier(user_ident)
    prod = _lookup_donation_product(product_id)
    if not acc or not prod:
        return web.Response(text="invalid user or product", status=400)

    res = db.grant_player_rewards(
        user_id=int(acc["user_id"]),
        gold=int(prod.get("gold", 0)),
        silver=int(prod.get("silver", 0)),
        free_xp=int(prod.get("free_xp", 0)),
        vip_days=int(prod.get("vip_days", 0)),
        provider="freekassa",
        tx_id=f"fk_{data.get('intid') or order_id}",
        product_id=product_id,
        amount_money=float(amount or prod.get("price", 0)),
        currency=str(prod.get("currency", "RUB")),
        note=prod.get("title", "FreeKassa"),
    )
    logger.info(f"[FREEKASSA] order={order_id} uid={acc['user_id']} granted={res['granted']}")
    return web.Response(text="YES", status=200)


# ------------------------------------------------------------------
# Protected Admin REST API (`/api/admin/*`)
# ------------------------------------------------------------------
async def handle_admin_overview(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    cfg = load_server_config()
    xmpp = request.app.get("xmpp")
    online = len(getattr(xmpp, "sessions", {})) if xmpp else 0
    summary = db.get_monetization_summary()
    return web.json_response(
        {
            "status": "ok",
            "server_name": cfg.get("server_name", "Total War: Arena Server"),
            "online_players": online,
            "vip_reward_multiplier": cfg.get("vip_reward_multiplier", 1.5),
            **summary,
        }
    )


async def handle_admin_players(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    q = (request.query.get("q") or "").strip()
    players = db.list_players_admin(search=q, limit=150)
    return web.json_response({"status": "ok", "players": players})


async def handle_admin_grant(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    ident = body.get("user_id") or body.get("username") or body.get("user")
    acc = db.find_user_by_identifier(ident)
    if not acc:
        return web.json_response({"status": "error", "message": f"Игрок не найден: {ident}"}, status=404)

    res = db.grant_player_rewards(
        user_id=int(acc["user_id"]),
        gold=int(body.get("gold") or 0),
        silver=int(body.get("silver") or 0),
        free_xp=int(body.get("free_xp") or 0),
        vip_days=int(body.get("vip_days") or 0),
        provider="admin",
        note=str(body.get("note") or "Ручная выдача администратором"),
    )
    logger.info(f"[ADMIN GRANT] uid={acc['user_id']} ({acc['username']}) -> {res['granted']}")
    return web.json_response({"status": "ok", **res})


async def handle_admin_promos_list(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    return web.json_response({"status": "ok", "promos": db.list_promo_codes()})


async def handle_admin_promos_create(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    try:
        promo = db.create_promo_code(
            code=str(body.get("code") or ""),
            gold=int(body.get("gold") or 0),
            silver=int(body.get("silver") or 0),
            free_xp=int(body.get("free_xp") or 0),
            vip_days=int(body.get("vip_days") or 0),
            max_uses=int(body.get("max_uses") if "max_uses" in body else 100),
            expires_at=int(body.get("expires_at") or 0),
            description=str(body.get("description") or ""),
        )
        return web.json_response({"status": "ok", "promo": promo})
    except ValueError as ex:
        return web.json_response({"status": "error", "message": str(ex)}, status=400)


async def handle_admin_promos_delete(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    code = request.match_info.get("code", "")
    deleted = db.delete_promo_code(code)
    return web.json_response({"status": "ok", "deleted": deleted, "code": code.upper()})


async def handle_admin_donations(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    return web.json_response({"status": "ok", "donations": db.get_donations_log(limit=150)})


async def handle_admin_config_get(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    return web.json_response(
        {
            "status": "ok",
            "server_config": load_server_config(),
            "shop_config": load_shop_config(),
        }
    )


async def handle_admin_config_save(request: web.Request) -> web.Response:
    err = _check_admin_auth(request)
    if err:
        return err
    body = await read_json_body(request)
    updated = []
    if isinstance(body.get("shop_config"), dict):
        save_shop_config(body["shop_config"])
        updated.append("shop_config")
    if isinstance(body.get("server_config"), dict):
        cur = load_server_config()
        cur.update(body["server_config"])
        with open(SERVER_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cur, f, indent=2, ensure_ascii=False)
        updated.append("server_config")
    return web.json_response({"status": "ok", "updated": updated})


# ------------------------------------------------------------------
# Built-in Web Store (`/shop`) & Protected Web Admin Panel (`/admin`)
# ------------------------------------------------------------------
_SHOP_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Total War: Arena — Магазин сервера</title>
<style>
  :root { --bg:#0d0f14; --card:#161a22; --card2:#1d222d; --gold:#d4af37; --gold2:#f2d16b; --text:#ece8df; --muted:#9aa3b2; --ok:#38b778; --err:#e05656; --border:#2a3040; }
  * { box-sizing:border-box; margin:0; padding:0; }
  body { background:radial-gradient(circle at top,#1c1914 0%,var(--bg) 55%); color:var(--text); font-family:"Segoe UI",system-ui,sans-serif; min-height:100vh; padding:28px 18px 60px; }
  .wrap { max-width:1120px; margin:0 auto; }
  header { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:16px; border-bottom:1px solid var(--border); padding-bottom:18px; margin-bottom:28px; }
  h1 { color:var(--gold); font-size:28px; letter-spacing:1px; text-transform:uppercase; }
  .sub { color:var(--muted); font-size:14px; margin-top:4px; }
  .pill { background:rgba(212,175,55,.12); border:1px solid rgba(212,175,55,.35); color:var(--gold2); padding:8px 14px; border-radius:8px; font-size:13px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(300px,1fr)); gap:18px; margin-bottom:36px; }
  .card { background:linear-gradient(180deg,var(--card2),var(--card)); border:1px solid var(--border); border-radius:12px; padding:20px; position:relative; display:flex; flex-direction:column; justify-content:space-between; transition:.15s border-color,.15s transform; }
  .card:hover { border-color:var(--gold); transform:translateY(-2px); }
  .badge { position:absolute; top:14px; right:14px; background:var(--gold); color:#111; font-weight:700; font-size:11px; padding:3px 9px; border-radius:20px; letter-spacing:.5px; }
  .title { font-size:19px; font-weight:700; color:#fff; margin-bottom:8px; padding-right:58px; }
  .desc { color:var(--muted); font-size:13.5px; line-height:1.45; margin-bottom:16px; }
  .rewards { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:18px; }
  .tag { background:#10131a; border:1px solid var(--border); border-radius:6px; padding:4px 9px; font-size:12.5px; color:var(--gold2); }
  .foot { display:flex; justify-content:space-between; align-items:center; gap:10px; border-top:1px solid var(--border); padding-top:14px; }
  .price { font-size:22px; font-weight:800; color:var(--gold); }
  .btn { background:linear-gradient(180deg,#e0be53,#b58d24); color:#12100b; border:none; border-radius:8px; padding:10px 18px; font-weight:700; cursor:pointer; font-size:14px; }
  .btn:hover { filter:brightness(1.08); }
  .promo-box { background:var(--card); border:1px solid var(--border); border-radius:12px; padding:22px; max-width:640px; }
  .promo-box h2 { color:var(--gold); font-size:18px; margin-bottom:12px; }
  .row { display:grid; grid-template-columns:1fr 1fr 1fr auto; gap:10px; }
  @media(max-width:720px){ .row { grid-template-columns:1fr; } }
  input { background:#0d1017; border:1px solid var(--border); color:#fff; border-radius:8px; padding:10px 12px; font-size:14px; width:100%; }
  input:focus { outline:none; border-color:var(--gold); }
  .msg { margin-top:12px; font-size:13.5px; }
  .ok { color:var(--ok); }
  .err { color:var(--err); }
  .hdr-right { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
  .lang-sw { display:inline-flex; background:#10131a; border:1px solid var(--border); border-radius:8px; padding:2px; gap:2px; }
  .lang-btn { background:transparent; border:none; color:var(--muted); font-weight:700; font-size:12px; padding:5px 10px; border-radius:6px; cursor:pointer; }
  .lang-btn.active { background:var(--gold); color:#111; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1 id="srvName">Total War: Arena — Магазин</h1>
      <div class="sub" id="shopSub">Официальный магазин сервера • Мгновенное зачисление на игровой аккаунт</div>
    </div>
    <div class="hdr-right">
      <div class="lang-sw">
        <button class="lang-btn active" data-lang="ru" onclick="setLang('ru')">RU</button>
        <button class="lang-btn" data-lang="en" onclick="setLang('en')">EN</button>
        <button class="lang-btn" data-lang="es" onclick="setLang('es')">ES</button>
      </div>
      <div class="pill" id="vipInfo">VIP бонус: +50% к серебру и опыту</div>
    </div>
  </header>

  <div class="grid" id="products"></div>

  <div class="promo-box">
    <h2 id="promoTitle">Активировать промокод</h2>
    <div class="row">
      <input id="pUser" placeholder="Логин аккаунта">
      <input id="pPass" type="password" placeholder="Пароль">
      <input id="pCode" placeholder="ПРОМОКОД">
      <button class="btn" id="promoBtn" onclick="redeemPromo()">Активировать</button>
    </div>
    <div class="msg" id="promoMsg"></div>
  </div>
</div>
<script>
const SHOP_I18N = {
  ru: {
    pageTitle: 'Total War: Arena — Магазин сервера',
    storeSuffix: ' — Магазин',
    sub: 'Официальный магазин сервера • Мгновенное зачисление на игровой аккаунт',
    vipBonus: (m) => `VIP бонус: +${m}% к серебру и опыту`,
    gold: (n) => `+${n.toLocaleString('ru-RU')} Золота`,
    vip: (n) => `+${n} дн. VIP`,
    silver: (n) => `+${n.toLocaleString('ru-RU')} Серебра`,
    fxp: (n) => `+${n.toLocaleString('ru-RU')} Своб. опыта`,
    buy: 'Купить',
    promoTitle: 'Активировать промокод',
    pUser: 'Логин аккаунта',
    pPass: 'Пароль',
    pCode: 'ПРОМОКОД',
    promoBtn: 'Активировать',
    checking: 'Проверка...',
    promoOk: (d) => `Промокод ${d.code} активирован! Начислено: Золото +${d.granted.gold}, Серебро +${d.granted.silver}, Своб. опыт +${d.granted.free_xp}, VIP +${d.granted.vip_days} дн.`,
    promoErr: 'Ошибка активации',
    connErr: 'Ошибка соединения с сервером',
    noGateway: (pid) => `Товар: ${pid}\n\nАдминистратор ещё не подключил платёжный шлюз (external_checkout_url в server_config.json).\nДля подключения ЮKassa / FreeKassa / Telegram-бота смотрите docs/MONETIZATION_AND_DONATIONS.md.`,
  },
  en: {
    pageTitle: 'Total War: Arena — Server Web Store',
    storeSuffix: ' — Web Store',
    sub: 'Official Server Store • Instant delivery to your in-game account',
    vipBonus: (m) => `VIP Bonus: +${m}% Silver & XP`,
    gold: (n) => `+${n.toLocaleString('en-US')} Gold`,
    vip: (n) => `+${n}d VIP`,
    silver: (n) => `+${n.toLocaleString('en-US')} Silver`,
    fxp: (n) => `+${n.toLocaleString('en-US')} Free XP`,
    buy: 'Buy',
    promoTitle: 'Redeem Promo Code',
    pUser: 'Account username',
    pPass: 'Password',
    pCode: 'PROMO CODE',
    promoBtn: 'Redeem',
    checking: 'Checking...',
    promoOk: (d) => `Promo code ${d.code} redeemed! Granted: Gold +${d.granted.gold}, Silver +${d.granted.silver}, Free XP +${d.granted.free_xp}, VIP +${d.granted.vip_days}d.`,
    promoErr: 'Redemption failed',
    connErr: 'Server connection error',
    noGateway: (pid) => `Product: ${pid}\n\nThe server admin has not linked a payment gateway yet (external_checkout_url in server_config.json).\nSee docs/en/MONETIZATION_AND_DONATIONS.md to connect Stripe / YooKassa / FreeKassa / Discord or Telegram bot.`,
  },
  es: {
    pageTitle: 'Total War: Arena — Tienda del Servidor',
    storeSuffix: ' — Tienda Web',
    sub: 'Tienda Oficial del Servidor • Entrega instantánea en tu cuenta del juego',
    vipBonus: (m) => `Bono VIP: +${m}% de Plata y EXP`,
    gold: (n) => `+${n.toLocaleString('es-ES')} Oro`,
    vip: (n) => `+${n}d VIP`,
    silver: (n) => `+${n.toLocaleString('es-ES')} Plata`,
    fxp: (n) => `+${n.toLocaleString('es-ES')} EXP Libre`,
    buy: 'Comprar',
    promoTitle: 'Canjear código promocional',
    pUser: 'Usuario de la cuenta',
    pPass: 'Contraseña',
    pCode: 'CÓDIGO PROMO',
    promoBtn: 'Canjear',
    checking: 'Comprobando...',
    promoOk: (d) => `¡Código ${d.code} canjeado! Recibido: Oro +${d.granted.gold}, Plata +${d.granted.silver}, EXP Libre +${d.granted.free_xp}, VIP +${d.granted.vip_days}d.`,
    promoErr: 'Error al canjear',
    connErr: 'Error de conexión con el servidor',
    noGateway: (pid) => `Producto: ${pid}\n\nEl administrador aún no ha vinculado una pasarela de pagos (external_checkout_url en server_config.json).\nConsulta docs/en/MONETIZATION_AND_DONATIONS.md para conectar Stripe / YooKassa / FreeKassa o un bot de Discord/Telegram.`,
  }
};
const DEFAULT_EN_PRODUCTS = {
  gold_1000: { title: '1,000 Gold', desc: 'Top up 1,000 Gold for premium units, commanders and VIP.', badge: '' },
  gold_5000: { title: '5,000 Gold (+10% bonus)', desc: 'Popular Gold pack for fast progression and your favorite commanders.', badge: 'HOT' },
  gold_15000: { title: '15,000 Gold (+20% bonus)', desc: 'Maximum Gold reserve for Tier VIII premium units and cosmetics.', badge: 'BEST VALUE' },
  vip_7d: { title: 'Premium Account (7 Days)', desc: '+50% Silver & XP after every battle + 4th daily quest slot.', badge: 'VIP' },
  vip_30d: { title: 'Premium Account (30 Days)', desc: 'Full month of VIP bonuses (+50% battle rewards & 4th daily quest slot).', badge: 'VIP 30D' },
  legatus_starter_pack: { title: 'Legatus Starter Pack (14d VIP + 3,000 Gold + 500k Silver)', desc: 'Ideal starter bundle for new commanders: VIP, Gold, Silver & Free XP.', badge: 'STARTER' },
};
const DEFAULT_ES_PRODUCTS = {
  gold_1000: { title: '1.000 de Oro', desc: 'Recarga 1.000 de Oro para unidades premium, comandantes y VIP.', badge: '' },
  gold_5000: { title: '5.000 de Oro (+10% extra)', desc: 'Paquete popular de Oro para progresar rápido y desbloquear comandantes.', badge: 'POPULAR' },
  gold_15000: { title: '15.000 de Oro (+20% extra)', desc: 'Reserva máxima de Oro para unidades premium de Nivel VIII y cosméticos.', badge: 'MEJOR VALOR' },
  vip_7d: { title: 'Cuenta Premium (7 días)', desc: '+50% de Plata y EXP en cada batalla + 4.ª misión diaria.', badge: 'VIP' },
  vip_30d: { title: 'Cuenta Premium (30 días)', desc: 'Un mes completo de bonificaciones VIP (+50% recompensas y 4.ª misión diaria).', badge: 'VIP 30D' },
  legatus_starter_pack: { title: 'Lote Inicial Legatus (14d VIP + 3.000 Oro + 500k Plata)', desc: 'Paquete inicial ideal para nuevos comandantes: VIP, Oro, Plata y EXP Libre.', badge: 'INICIAL' },
};
let CATALOG = null;
const _rawShopLang = (new URLSearchParams(location.search).get('lang') || localStorage.getItem('twa_ui_lang') || 'ru').toLowerCase();
let LANG = ['ru', 'en', 'es'].includes(_rawShopLang) ? _rawShopLang : 'ru';
localStorage.setItem('twa_ui_lang', LANG);

function setLang(l) {
  LANG = ['ru', 'en', 'es'].includes(l) ? l : 'ru';
  localStorage.setItem('twa_ui_lang', LANG);
  document.documentElement.lang = LANG;
  renderStore();
}
function renderStore() {
  const T = SHOP_I18N[LANG];
  document.title = T.pageTitle;
  document.querySelectorAll('.lang-btn').forEach(b => b.classList.toggle('active', b.dataset.lang === LANG));
  document.getElementById('shopSub').textContent = T.sub;
  document.getElementById('promoTitle').textContent = T.promoTitle;
  document.getElementById('pUser').placeholder = T.pUser;
  document.getElementById('pPass').placeholder = T.pPass;
  document.getElementById('pCode').placeholder = T.pCode;
  document.getElementById('promoBtn').textContent = T.promoBtn;
  if (!CATALOG) return;
  document.getElementById('srvName').textContent = CATALOG.server_name + T.storeSuffix;
  const mult = Math.round(((CATALOG.vip_reward_multiplier || 1.5) - 1) * 100);
  document.getElementById('vipInfo').textContent = T.vipBonus(mult);
  const box = document.getElementById('products');
  box.innerHTML = '';
  for (const p of (CATALOG.donation_products || [])) {
    const defLoc = LANG === 'en' ? (DEFAULT_EN_PRODUCTS[p.product_id] || {}) : (LANG === 'es' ? (DEFAULT_ES_PRODUCTS[p.product_id] || {}) : {});
    const title = LANG === 'en' ? (p.title_en || defLoc.title || p.title) : (LANG === 'es' ? (p.title_es || defLoc.title || p.title_en || p.title) : p.title);
    const desc = LANG === 'en' ? (p.description_en || defLoc.desc || p.description || '') : (LANG === 'es' ? (p.description_es || defLoc.desc || p.description_en || p.description || '') : (p.description || ''));
    const badge = LANG === 'en' ? (p.badge_en !== undefined ? p.badge_en : (defLoc.badge !== undefined ? defLoc.badge : p.badge)) : (LANG === 'es' ? (p.badge_es !== undefined ? p.badge_es : (defLoc.badge !== undefined ? defLoc.badge : p.badge)) : p.badge);
    const tags = [];
    if (p.gold > 0) tags.push(T.gold(p.gold));
    if (p.vip_days > 0) tags.push(T.vip(p.vip_days));
    if (p.silver > 0) tags.push(T.silver(p.silver));
    if (p.free_xp > 0) tags.push(T.fxp(p.free_xp));
    const el = document.createElement('div');
    el.className = 'card';
    el.innerHTML = `
      ${badge ? `<div class="badge">${badge}</div>` : ''}
      <div>
        <div class="title">${title}</div>
        <div class="desc">${desc}</div>
        <div class="rewards">${tags.map(t => `<span class="tag">${t}</span>`).join('')}</div>
      </div>
      <div class="foot">
        <div class="price">${p.price} ${p.currency || CATALOG.store_currency || 'RUB'}</div>
        <button class="btn" onclick="buyProduct('${p.product_id}')">${T.buy}</button>
      </div>`;
    box.appendChild(el);
  }
}
async function loadStore() {
  const r = await fetch('/api/store/catalog');
  CATALOG = await r.json();
  renderStore();
}
function buyProduct(pid) {
  const T = SHOP_I18N[LANG];
  const base = (CATALOG && CATALOG.external_checkout_url || '').trim();
  if (base) {
    const sep = base.includes('?') ? '&' : '?';
    window.open(`${base}${sep}product_id=${encodeURIComponent(pid)}`, '_blank');
  } else {
    alert(T.noGateway(pid));
  }
}
async function redeemPromo() {
  const T = SHOP_I18N[LANG];
  const msg = document.getElementById('promoMsg');
  msg.className = 'msg';
  msg.textContent = T.checking;
  try {
    const r = await fetch('/api/promo/redeem', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        username: document.getElementById('pUser').value.trim(),
        password: document.getElementById('pPass').value,
        code: document.getElementById('pCode').value.trim()
      })
    });
    const d = await r.json();
    if (d.status === 'ok') {
      msg.className = 'msg ok';
      msg.textContent = T.promoOk(d);
    } else {
      msg.className = 'msg err';
      msg.textContent = d.message || T.promoErr;
    }
  } catch (e) {
    msg.className = 'msg err';
    msg.textContent = T.connErr;
  }
}
loadStore();
</script>
</body>
</html>
"""

_ADMIN_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Total War: Arena — Админ-панель сервера</title>
<style>
  :root { --bg:#0c0e13; --panel:#141821; --panel2:#1b202c; --gold:#d4af37; --gold2:#f0ce63; --text:#ece9e1; --muted:#929cae; --border:#283042; --ok:#38b778; --err:#e25555; }
  * { box-sizing:border-box; margin:0; padding:0; }
  body { background:var(--bg); color:var(--text); font-family:"Segoe UI",system-ui,sans-serif; min-height:100vh; }
  .login-wrap { display:flex; align-items:center; justify-content:center; min-height:100vh; padding:20px; }
  .login-card { background:var(--panel); border:1px solid var(--border); border-radius:14px; padding:32px; width:100%; max-width:420px; }
  .login-card h1 { color:var(--gold); font-size:22px; margin-bottom:8px; }
  .login-card p { color:var(--muted); font-size:13px; margin-bottom:18px; }
  .app { display:none; max-width:1280px; margin:0 auto; padding:22px 18px 60px; }
  .top { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; border-bottom:1px solid var(--border); padding-bottom:14px; margin-bottom:20px; }
  .top h1 { color:var(--gold); font-size:22px; }
  .tabs { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:20px; }
  .tab { background:var(--panel); border:1px solid var(--border); color:var(--muted); padding:9px 16px; border-radius:8px; cursor:pointer; font-weight:600; font-size:13.5px; }
  .tab.active { background:rgba(212,175,55,.15); border-color:var(--gold); color:var(--gold2); }
  .stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:12px; margin-bottom:22px; }
  .stat { background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:16px; }
  .stat .k { color:var(--muted); font-size:12px; text-transform:uppercase; }
  .stat .v { color:var(--gold2); font-size:24px; font-weight:800; margin-top:4px; }
  .card { background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:18px; margin-bottom:18px; }
  .card h2 { color:var(--gold); font-size:16px; margin-bottom:14px; }
  input, textarea { background:#0b0d12; border:1px solid var(--border); color:#fff; border-radius:7px; padding:9px 11px; font-size:13.5px; width:100%; font-family:inherit; }
  textarea { font-family:Consolas,monospace; min-height:280px; }
  input:focus, textarea:focus { outline:none; border-color:var(--gold); }
  .btn { background:linear-gradient(180deg,#e0be53,#b58d24); color:#12100b; border:none; border-radius:7px; padding:9px 15px; font-weight:700; cursor:pointer; font-size:13.5px; }
  .btn.sec { background:var(--panel2); color:var(--text); border:1px solid var(--border); }
  .btn.del { background:#3a171b; color:#ff9090; border:1px solid #6c272e; padding:5px 10px; font-size:12px; }
  .form-row { display:grid; grid-template-columns:repeat(auto-fit,minmax(130px,1fr)); gap:10px; margin-bottom:10px; }
  table { width:100%; border-collapse:collapse; font-size:13px; }
  th, td { padding:10px 8px; border-bottom:1px solid var(--border); text-align:left; }
  th { color:var(--muted); font-weight:600; font-size:12px; text-transform:uppercase; }
  tr:hover td { background:rgba(255,255,255,.02); }
  .pill-ok { background:rgba(56,183,120,.15); color:var(--ok); padding:2px 8px; border-radius:12px; font-size:11.5px; }
  .pill-no { background:rgba(255,255,255,.07); color:var(--muted); padding:2px 8px; border-radius:12px; font-size:11.5px; }
  .toast { position:fixed; right:20px; bottom:20px; background:#1e2636; border:1px solid var(--gold); color:#fff; padding:12px 18px; border-radius:10px; display:none; z-index:99; }
  .sec-pane { display:none; }
  .sec-pane.active { display:block; }
  .lang-sw { display:inline-flex; align-items:center; background:#0b0d12; border:1px solid var(--border); border-radius:7px; padding:2px; gap:2px; }
  .lang-btn { background:transparent; border:none; color:var(--muted); font-weight:700; font-size:12px; padding:5px 9px; border-radius:5px; cursor:pointer; }
  .lang-btn.active { background:var(--gold); color:#111; }
</style>
</head>
<body>
<div class="login-wrap" id="loginView">
  <div class="login-card">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
      <h1 style="margin:0;">TWA Server Admin</h1>
      <div class="lang-sw">
        <button class="lang-btn active" data-lang="ru" onclick="setAdminLang('ru')">RU</button>
        <button class="lang-btn" data-lang="en" onclick="setAdminLang('en')">EN</button>
        <button class="lang-btn" data-lang="es" onclick="setAdminLang('es')">ES</button>
      </div>
    </div>
    <p id="loginDesc">Введите ключ <code>monetization.admin_api_key</code> из <code>server_config.json</code></p>
    <input id="adminKeyInput" type="password" placeholder="Admin API Key" onkeydown="if(event.key==='Enter')doLogin()">
    <div style="margin-top:12px;display:flex;gap:10px;align-items:center;">
      <button class="btn" id="loginBtn" onclick="doLogin()">Войти</button>
      <span id="loginErr" style="color:var(--err);font-size:13px;"></span>
    </div>
  </div>
</div>

<div class="app" id="appView">
  <div class="top">
    <div>
      <h1 id="srvTitle">Total War: Arena — Админ-панель</h1>
      <div id="srvSub" style="color:var(--muted);font-size:13px;">Управление игроками, донатом, VIP, промокодами и экономикой</div>
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
      <div class="lang-sw">
        <button class="lang-btn active" data-lang="ru" onclick="setAdminLang('ru')">RU</button>
        <button class="lang-btn" data-lang="en" onclick="setAdminLang('en')">EN</button>
        <button class="lang-btn" data-lang="es" onclick="setAdminLang('es')">ES</button>
      </div>
      <a href="/admin2" id="btnAdmin2" class="btn" style="text-decoration:none;">Админка v2 (Pro)</a>
      <a href="/shop" id="btnShopLink" target="_blank" class="btn sec" style="text-decoration:none;">Открыть /shop</a>
      <button class="btn sec" id="btnRefresh" onclick="refreshAll()">Обновить</button>
      <button class="btn sec" id="btnLogout" onclick="logout()">Выйти</button>
    </div>
  </div>

  <div class="stats" id="statsGrid"></div>

  <div class="tabs">
    <button class="tab active" id="tabPlayers" onclick="switchTab('players', this)">Игроки и выдача</button>
    <button class="tab" id="tabPromos" onclick="switchTab('promos', this)">Промокоды</button>
    <button class="tab" id="tabDonations" onclick="switchTab('donations', this)">История донатов</button>
    <button class="tab" id="tabConfig" onclick="switchTab('config', this)">Настройки магазина / сервера</button>
  </div>

  <div id="pane-players" class="sec-pane active">
    <div class="card">
      <h2 id="hGrant">Выдать валюту / VIP игроку</h2>
      <div class="form-row">
        <input id="gUser" placeholder="Логин или ID (напр. 10001)">
        <input id="gGold" type="number" placeholder="Золото (+)" value="1000">
        <input id="gSilver" type="number" placeholder="Серебро (+)" value="0">
        <input id="gFxp" type="number" placeholder="Своб. опыт (+)" value="0">
        <input id="gVip" type="number" placeholder="VIP дней (+)" value="0">
        <input id="gNote" placeholder="Комментарий" value="Выдача админом">
        <button class="btn" id="btnGrant" onclick="grantPlayer()">Выдать</button>
      </div>
    </div>
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:12px;">
        <h2 id="hPlayers" style="margin:0;">Список игроков</h2>
        <input id="pSearch" placeholder="Поиск по логину или ID..." style="max-width:280px;" oninput="loadPlayers()">
      </div>
      <div style="overflow-x:auto;">
        <table>
          <thead><tr id="thPlayers"><th>ID</th><th>Логин</th><th>Золото</th><th>Серебро</th><th>Своб. опыт</th><th>VIP</th><th>Бои / Победы</th><th>MMR</th><th></th></tr></thead>
          <tbody id="playersBody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <div id="pane-promos" class="sec-pane">
    <div class="card">
      <h2 id="hPromoCreate">Создать промокод</h2>
      <div class="form-row">
        <input id="prCode" placeholder="Код (напр. ARENA2026)">
        <input id="prGold" type="number" placeholder="Золото" value="500">
        <input id="prSilver" type="number" placeholder="Серебро" value="100000">
        <input id="prFxp" type="number" placeholder="Своб. опыт" value="5000">
        <input id="prVip" type="number" placeholder="VIP дней" value="3">
        <input id="prMax" type="number" placeholder="Макс. активаций (0=безлимит)" value="100">
        <input id="prDesc" placeholder="Описание" value="Стартовый бонус">
        <button class="btn" id="btnCreatePromo" onclick="createPromo()">Создать</button>
      </div>
    </div>
    <div class="card">
      <h2 id="hPromos">Активные промокоды</h2>
      <div style="overflow-x:auto;">
        <table>
          <thead><tr id="thPromos"><th>Код</th><th>Награда</th><th>Использовано</th><th>Описание</th><th></th></tr></thead>
          <tbody id="promosBody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <div id="pane-donations" class="sec-pane">
    <div class="card">
      <h2 id="hDonations">История донатов, выдач и промокодов</h2>
      <div style="overflow-x:auto;">
        <table>
          <thead><tr id="thDonations"><th>Время</th><th>TX ID</th><th>Игрок</th><th>Источник</th><th>Сумма</th><th>Начислено</th><th>Комментарий</th></tr></thead>
          <tbody id="donationsBody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <div id="pane-config" class="sec-pane">
    <div class="card">
      <h2 id="hShopCfg">Магазин и донат-пакеты (shop_config.json) — применяются без перезапуска!</h2>
      <textarea id="shopCfgBox"></textarea>
      <div style="margin-top:10px;"><button class="btn" id="btnSaveShop" onclick="saveShopCfg()">Сохранить shop_config.json</button></div>
    </div>
    <div class="card">
      <h2 id="hSrvCfg">Конфигурация сервера (server_config.json)</h2>
      <textarea id="srvCfgBox"></textarea>
      <div style="margin-top:10px;"><button class="btn" id="btnSaveSrv" onclick="saveSrvCfg()">Сохранить server_config.json</button></div>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>
<script>
const ADM_I18N = {
  ru: {
    title: 'Total War: Arena — Админ-панель сервера',
    loginDesc: 'Введите ключ <code>monetization.admin_api_key</code> из <code>server_config.json</code>',
    loginBtn: 'Войти',
    admSuffix: ' — Админ-панель',
    sub: 'Управление игроками, донатом, VIP, промокодами и экономикой',
    btnAdmin2: 'Админка v2 (Pro)', btnShop: 'Открыть /shop', btnRefresh: 'Обновить', btnLogout: 'Выйти',
    tabs: ['Игроки и выдача', 'Промокоды', 'История донатов', 'Настройки магазина / сервера'],
    hGrant: 'Выдать валюту / VIP игроку', btnGrant: 'Выдать',
    gPh: ['Логин или ID (напр. 10001)', 'Золото (+)', 'Серебро (+)', 'Своб. опыт (+)', 'VIP дней (+)', 'Комментарий'],
    hPlayers: 'Список игроков', pSearch: 'Поиск по логину или ID...',
    thPlayers: ['ID', 'Логин', 'Золото', 'Серебро', 'Своб. опыт', 'VIP', 'Бои / Победы', 'MMR', ''],
    hPromoCreate: 'Создать промокод', btnCreatePromo: 'Создать', hPromos: 'Активные промокоды',
    prPh: ['Код (напр. ARENA2026)', 'Золото', 'Серебро', 'Своб. опыт', 'VIP дней', 'Макс. активаций (0=безлимит)', 'Описание'],
    thPromos: ['Код', 'Награда', 'Использовано', 'Описание', ''],
    hDonations: 'История донатов, выдач и промокодов',
    thDonations: ['Время', 'TX ID', 'Игрок', 'Источник', 'Сумма', 'Начислено', 'Комментарий'],
    hShopCfg: 'Магазин и донат-пакеты (shop_config.json) — применяются без перезапуска!',
    btnSaveShop: 'Сохранить shop_config.json',
    hSrvCfg: 'Конфигурация сервера (server_config.json)',
    btnSaveSrv: 'Сохранить server_config.json',
    stats: ['Игроков всего', 'Сейчас онлайн', 'Активных VIP', 'Сыграно боёв', 'Платных донатов', 'Выручка', 'Промокодов / Активаций'],
    vipH: (h) => `${h} ч`, vipNo: 'нет', pick: 'Выбрать', del: 'Удалить',
    promoReward: (p) => `Золото: ${p.gold} | Серебро: ${p.silver} | FXP: ${p.free_xp} | VIP: ${p.vip_days}д`,
    tGrant: (d) => `Выдано игроку ${d.username}! Новый баланс золота: ${d.balances.gold}`,
    tPromoAdd: (c) => `Промокод ${c} создан!`, tPromoDel: (c) => `Промокод ${c} удалён`,
    tShopOk: 'shop_config.json сохранён и сразу применён!', tSrvOk: 'server_config.json сохранён!',
    tErr: 'Ошибка: ', tJsonErr: 'Ошибка JSON: ', locale: 'ru-RU', daySuf: 'д',
  },
  en: {
    title: 'Total War: Arena — Server Admin Panel',
    loginDesc: 'Enter <code>monetization.admin_api_key</code> from <code>server_config.json</code>',
    loginBtn: 'Sign In',
    admSuffix: ' — Admin Panel',
    sub: 'Manage players, donations, VIP, promo codes & server economy',
    btnAdmin2: 'Admin v2 (Pro)', btnShop: 'Open /shop', btnRefresh: 'Refresh', btnLogout: 'Sign Out',
    tabs: ['Players & Grants', 'Promo Codes', 'Donations History', 'Shop / Server Config'],
    hGrant: 'Grant Currency / VIP to Player', btnGrant: 'Grant',
    gPh: ['Username or ID (e.g. 10001)', 'Gold (+)', 'Silver (+)', 'Free XP (+)', 'VIP Days (+)', 'Note'],
    hPlayers: 'Players List', pSearch: 'Search by username or ID...',
    thPlayers: ['ID', 'Username', 'Gold', 'Silver', 'Free XP', 'VIP', 'Battles / Wins', 'MMR', ''],
    hPromoCreate: 'Create Promo Code', btnCreatePromo: 'Create', hPromos: 'Active Promo Codes',
    prPh: ['Code (e.g. ARENA2026)', 'Gold', 'Silver', 'Free XP', 'VIP Days', 'Max Uses (0=unlimited)', 'Description'],
    thPromos: ['Code', 'Reward', 'Used', 'Description', ''],
    hDonations: 'Donations, Grants & Promo Redemptions History',
    thDonations: ['Time', 'TX ID', 'Player', 'Source', 'Amount', 'Granted', 'Note'],
    hShopCfg: 'Store & Donation Products (shop_config.json) — hot-applied without restart!',
    btnSaveShop: 'Save shop_config.json',
    hSrvCfg: 'Server Configuration (server_config.json)',
    btnSaveSrv: 'Save server_config.json',
    stats: ['Total Players', 'Online Now', 'Active VIPs', 'Total Battles', 'Paid Donations', 'Revenue', 'Promos / Redemptions'],
    vipH: (h) => `${h} h`, vipNo: 'none', pick: 'Select', del: 'Delete',
    promoReward: (p) => `Gold: ${p.gold} | Silver: ${p.silver} | FXP: ${p.free_xp} | VIP: ${p.vip_days}d`,
    tGrant: (d) => `Granted to ${d.username}! New Gold balance: ${d.balances.gold}`,
    tPromoAdd: (c) => `Promo code ${c} created!`, tPromoDel: (c) => `Promo code ${c} deleted`,
    tShopOk: 'shop_config.json saved and applied live!', tSrvOk: 'server_config.json saved!',
    tErr: 'Error: ', tJsonErr: 'JSON Error: ', locale: 'en-US', daySuf: 'd',
  },
  es: {
    title: 'Total War: Arena — Panel de Administración',
    loginDesc: 'Introduce <code>monetization.admin_api_key</code> desde <code>server_config.json</code>',
    loginBtn: 'Iniciar sesión',
    admSuffix: ' — Panel de Administración',
    sub: 'Gestiona jugadores, donaciones, VIP, códigos promocionales y economía',
    btnAdmin2: 'Admin v2 (Pro)', btnShop: 'Abrir /shop', btnRefresh: 'Actualizar', btnLogout: 'Salir',
    tabs: ['Jugadores y entregas', 'Códigos Promo', 'Historial de donaciones', 'Configuración Tienda / Servidor'],
    hGrant: 'Entregar divisas / VIP al jugador', btnGrant: 'Entregar',
    gPh: ['Usuario o ID (ej. 10001)', 'Oro (+)', 'Plata (+)', 'EXP Libre (+)', 'Días VIP (+)', 'Nota'],
    hPlayers: 'Lista de jugadores', pSearch: 'Buscar por usuario o ID...',
    thPlayers: ['ID', 'Usuario', 'Oro', 'Plata', 'EXP Libre', 'VIP', 'Batallas / Victorias', 'MMR', ''],
    hPromoCreate: 'Crear código promocional', btnCreatePromo: 'Crear', hPromos: 'Códigos promocionales activos',
    prPh: ['Código (ej. ARENA2026)', 'Oro', 'Plata', 'EXP Libre', 'Días VIP', 'Usos máx. (0=ilimitado)', 'Descripción'],
    thPromos: ['Código', 'Recompensa', 'Usado', 'Descripción', ''],
    hDonations: 'Historial de donaciones, entregas y códigos',
    thDonations: ['Fecha', 'TX ID', 'Jugador', 'Origen', 'Importe', 'Entregado', 'Nota'],
    hShopCfg: 'Tienda y productos de donación (shop_config.json) — ¡aplicación instantánea!',
    btnSaveShop: 'Guardar shop_config.json',
    hSrvCfg: 'Configuración del servidor (server_config.json)',
    btnSaveSrv: 'Guardar server_config.json',
    stats: ['Jugadores totales', 'En línea ahora', 'VIP activos', 'Batallas jugadas', 'Donaciones pagadas', 'Ingresos', 'Códigos / Canjes'],
    vipH: (h) => `${h} h`, vipNo: 'no', pick: 'Elegir', del: 'Eliminar',
    promoReward: (p) => `Oro: ${p.gold} | Plata: ${p.silver} | FXP: ${p.free_xp} | VIP: ${p.vip_days}d`,
    tGrant: (d) => `¡Entregado a ${d.username}! Nuevo saldo de Oro: ${d.balances.gold}`,
    tPromoAdd: (c) => `¡Código promocional ${c} creado!`, tPromoDel: (c) => `Código ${c} eliminado`,
    tShopOk: '¡shop_config.json guardado y aplicado en vivo!', tSrvOk: '¡server_config.json guardado!',
    tErr: 'Error: ', tJsonErr: 'Error JSON: ', locale: 'es-ES', daySuf: 'd',
  }
};
const _rawAdmLang = (new URLSearchParams(location.search).get('lang') || localStorage.getItem('twa_ui_lang') || 'ru').toLowerCase();
let LANG = ['ru', 'en', 'es'].includes(_rawAdmLang) ? _rawAdmLang : 'ru';
localStorage.setItem('twa_ui_lang', LANG);
let KEY = sessionStorage.getItem('twa_admin_key') || '';

function setAdminLang(l) {
  LANG = ['ru', 'en', 'es'].includes(l) ? l : 'ru';
  localStorage.setItem('twa_ui_lang', LANG);
  document.documentElement.lang = LANG;
  applyAdminLang();
  if (KEY && document.getElementById('appView').style.display === 'block') refreshAll();
}
function applyAdminLang() {
  const T = ADM_I18N[LANG];
  document.title = T.title;
  document.querySelectorAll('.lang-btn').forEach(b => b.classList.toggle('active', b.dataset.lang === LANG));
  document.getElementById('loginDesc').innerHTML = T.loginDesc;
  document.getElementById('loginBtn').textContent = T.loginBtn;
  document.getElementById('srvSub').textContent = T.sub;
  document.getElementById('btnAdmin2').textContent = T.btnAdmin2;
  document.getElementById('btnShopLink').textContent = T.btnShop;
  document.getElementById('btnRefresh').textContent = T.btnRefresh;
  document.getElementById('btnLogout').textContent = T.btnLogout;
  ['tabPlayers','tabPromos','tabDonations','tabConfig'].forEach((id, i) => document.getElementById(id).textContent = T.tabs[i]);
  document.getElementById('hGrant').textContent = T.hGrant;
  document.getElementById('btnGrant').textContent = T.btnGrant;
  ['gUser','gGold','gSilver','gFxp','gVip','gNote'].forEach((id, i) => document.getElementById(id).placeholder = T.gPh[i]);
  document.getElementById('hPlayers').textContent = T.hPlayers;
  document.getElementById('pSearch').placeholder = T.pSearch;
  document.getElementById('thPlayers').innerHTML = T.thPlayers.map(x => `<th>${x}</th>`).join('');
  document.getElementById('hPromoCreate').textContent = T.hPromoCreate;
  document.getElementById('btnCreatePromo').textContent = T.btnCreatePromo;
  document.getElementById('hPromos').textContent = T.hPromos;
  ['prCode','prGold','prSilver','prFxp','prVip','prMax','prDesc'].forEach((id, i) => document.getElementById(id).placeholder = T.prPh[i]);
  document.getElementById('thPromos').innerHTML = T.thPromos.map(x => `<th>${x}</th>`).join('');
  document.getElementById('hDonations').textContent = T.hDonations;
  document.getElementById('thDonations').innerHTML = T.thDonations.map(x => `<th>${x}</th>`).join('');
  document.getElementById('hShopCfg').textContent = T.hShopCfg;
  document.getElementById('btnSaveShop').textContent = T.btnSaveShop;
  document.getElementById('hSrvCfg').textContent = T.hSrvCfg;
  document.getElementById('btnSaveSrv').textContent = T.btnSaveSrv;
}
function toast(t) {
  const el = document.getElementById('toast');
  el.textContent = t; el.style.display = 'block';
  clearTimeout(window._tt); window._tt = setTimeout(() => el.style.display = 'none', 3200);
}
async function api(path, opts={}) {
  const headers = Object.assign({'X-Admin-Key': KEY, 'Content-Type': 'application/json'}, opts.headers || {});
  const r = await fetch(path, Object.assign({}, opts, {headers}));
  const d = await r.json();
  if (!r.ok) throw new Error(d.message || 'HTTP ' + r.status);
  return d;
}
async function doLogin() {
  KEY = document.getElementById('adminKeyInput').value.trim();
  document.getElementById('loginErr').textContent = '';
  try {
    await api('/api/admin/overview');
    sessionStorage.setItem('twa_admin_key', KEY);
    document.getElementById('loginView').style.display = 'none';
    document.getElementById('appView').style.display = 'block';
    refreshAll();
  } catch (e) {
    document.getElementById('loginErr').textContent = e.message;
  }
}
function logout() {
  sessionStorage.removeItem('twa_admin_key'); KEY = '';
  document.getElementById('appView').style.display = 'none';
  document.getElementById('loginView').style.display = 'flex';
}
function switchTab(id, btn) {
  document.querySelectorAll('.sec-pane').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  document.getElementById('pane-' + id).classList.add('active');
  btn.classList.add('active');
}
async function refreshAll() {
  await Promise.all([loadOverview(), loadPlayers(), loadPromos(), loadDonations(), loadConfigs()]);
}
async function loadOverview() {
  const T = ADM_I18N[LANG];
  const d = await api('/api/admin/overview');
  document.getElementById('srvTitle').textContent = d.server_name + T.admSuffix;
  const rev = Object.entries(d.revenue_by_currency || {}).map(([c,v]) => `${v} ${c}`).join(' / ') || '0 RUB';
  const vals = [d.total_players, d.online_players, d.active_vips, d.total_battles, d.paid_donations_count, rev, `${d.promos_count} / ${d.promo_redemptions}`];
  document.getElementById('statsGrid').innerHTML = T.stats.map((k, i) => `<div class="stat"><div class="k">${k}</div><div class="v">${vals[i]}</div></div>`).join('');
}
async function loadPlayers() {
  const T = ADM_I18N[LANG];
  const q = encodeURIComponent(document.getElementById('pSearch').value.trim());
  const d = await api('/api/admin/players?q=' + q);
  document.getElementById('playersBody').innerHTML = (d.players || []).map(p => `
    <tr>
      <td>${p.user_id}</td>
      <td><b>${p.username}</b></td>
      <td style="color:var(--gold2)">${p.gold.toLocaleString(T.locale)}</td>
      <td>${p.silver.toLocaleString(T.locale)}</td>
      <td>${p.free_xp.toLocaleString(T.locale)}</td>
      <td>${p.vip_active ? `<span class="pill-ok">${T.vipH(p.vip_remaining_hours)}</span>` : `<span class="pill-no">${T.vipNo}</span>`}</td>
      <td>${p.battles} / ${p.wins}</td>
      <td>${p.mmr}</td>
      <td><button class="btn sec" style="padding:4px 10px;font-size:12px;" onclick="document.getElementById('gUser').value='${p.username}'">${T.pick}</button></td>
    </tr>`).join('');
}
async function grantPlayer() {
  const T = ADM_I18N[LANG];
  try {
    const d = await api('/api/admin/grant', {
      method: 'POST',
      body: JSON.stringify({
        user: document.getElementById('gUser').value.trim(),
        gold: +document.getElementById('gGold').value || 0,
        silver: +document.getElementById('gSilver').value || 0,
        free_xp: +document.getElementById('gFxp').value || 0,
        vip_days: +document.getElementById('gVip').value || 0,
        note: document.getElementById('gNote').value.trim()
      })
    });
    toast(T.tGrant(d));
    refreshAll();
  } catch (e) { toast(T.tErr + e.message); }
}
async function loadPromos() {
  const T = ADM_I18N[LANG];
  const d = await api('/api/admin/promos');
  document.getElementById('promosBody').innerHTML = (d.promos || []).map(p => `
    <tr>
      <td><b style="color:var(--gold2)">${p.code}</b></td>
      <td>${T.promoReward(p)}</td>
      <td>${p.used_count} / ${p.max_uses === 0 ? '∞' : p.max_uses}</td>
      <td>${p.description || ''}</td>
      <td><button class="btn del" onclick="delPromo('${p.code}')">${T.del}</button></td>
    </tr>`).join('');
}
async function createPromo() {
  const T = ADM_I18N[LANG];
  try {
    const d = await api('/api/admin/promos', {
      method: 'POST',
      body: JSON.stringify({
        code: document.getElementById('prCode').value.trim(),
        gold: +document.getElementById('prGold').value || 0,
        silver: +document.getElementById('prSilver').value || 0,
        free_xp: +document.getElementById('prFxp').value || 0,
        vip_days: +document.getElementById('prVip').value || 0,
        max_uses: +document.getElementById('prMax').value || 0,
        description: document.getElementById('prDesc').value.trim()
      })
    });
    toast(T.tPromoAdd(d.promo.code));
    document.getElementById('prCode').value = '';
    refreshAll();
  } catch (e) { toast(T.tErr + e.message); }
}
async function delPromo(code) {
  const T = ADM_I18N[LANG];
  await api('/api/admin/promos/' + encodeURIComponent(code), {method: 'DELETE'});
  toast(T.tPromoDel(code));
  refreshAll();
}
async function loadDonations() {
  const T = ADM_I18N[LANG];
  const d = await api('/api/admin/donations');
  document.getElementById('donationsBody').innerHTML = (d.donations || []).map(x => `
    <tr>
      <td>${new Date(x.created_at * 1000).toLocaleString(T.locale)}</td>
      <td style="font-family:monospace;font-size:11.5px;">${x.tx_id}</td>
      <td><b>${x.username}</b> (#${x.user_id})</td>
      <td>${x.provider}</td>
      <td>${x.amount_money > 0 ? `${x.amount_money} ${x.currency}` : '—'}</td>
      <td>G:${x.gold} S:${x.silver} FXP:${x.free_xp} VIP:${x.vip_days}${T.daySuf}</td>
      <td>${x.note || ''}</td>
    </tr>`).join('');
}
async function loadConfigs() {
  const d = await api('/api/admin/config');
  document.getElementById('shopCfgBox').value = JSON.stringify(d.shop_config, null, 2);
  document.getElementById('srvCfgBox').value = JSON.stringify(d.server_config, null, 2);
}
async function saveShopCfg() {
  const T = ADM_I18N[LANG];
  try {
    const parsed = JSON.parse(document.getElementById('shopCfgBox').value);
    await api('/api/admin/config', {method: 'POST', body: JSON.stringify({shop_config: parsed})});
    toast(T.tShopOk);
  } catch (e) { toast(T.tJsonErr + e.message); }
}
async function saveSrvCfg() {
  const T = ADM_I18N[LANG];
  try {
    const parsed = JSON.parse(document.getElementById('srvCfgBox').value);
    await api('/api/admin/config', {method: 'POST', body: JSON.stringify({server_config: parsed})});
    toast(T.tSrvOk);
  } catch (e) { toast(T.tJsonErr + e.message); }
}
applyAdminLang();
if (KEY) {
  document.getElementById('adminKeyInput').value = KEY;
  doLogin();
}
</script>
</body>
</html>
"""


async def handle_web_shop(request: web.Request) -> web.Response:
    return web.Response(text=_SHOP_HTML, content_type="text/html", charset="utf-8")


async def handle_web_admin(request: web.Request) -> web.Response:
    mcfg = _mon_cfg()
    if not mcfg.get("admin_panel_enabled", True):
        return web.Response(text="Admin panel is disabled in server_config.json", status=403)
    return web.Response(text=_ADMIN_HTML, content_type="text/html", charset="utf-8")

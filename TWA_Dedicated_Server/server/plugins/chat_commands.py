"""
Built-in Server Plugin: In-Game Chat Commands (`/help`, `/online`, `/stats`, `/balance`, `/ping`)
Runs automatically on every XMPP Global / Party / Lobby chat message!
"""

PLUGIN_META = {
    "name": "Chat Commands (/help, /online, /stats, /balance)",
    "version": "1.0",
    "author": "TWA Open Server",
    "description": "Добавляет живые команды в игровой чат: /help, /online, /stats, /balance, /ping.",
}


def on_load(ctx):
    ctx.log("Команды игрового чата активированы (/help, /online, /stats, /balance, /ping)")


def on_chat_message(ctx, user_id, username, room_jid, text):
    cmd = (text or "").strip().lower()
    if not cmd.startswith("/"):
        return None

    if cmd == "/help":
        return "Доступные команды: /online — онлайн, /stats — ваша статистика, /balance — баланс, /ping — проверка связи"

    if cmd == "/ping":
        return f"Pong! Игрок {username} (#{user_id}) на связи."

    if cmd == "/online":
        xmpp = ctx.app.get("xmpp") if ctx.app else None
        online = len(xmpp.online_user_ids()) if xmpp else 0
        mm = ctx.app.get("matchmaker") if ctx.app else None
        q = mm.get_queue_counts()["players"] if mm else 0
        return f"Онлайн на сервере: {online} | В очереди: {q}"

    if cmd == "/balance" and str(user_id).isdigit():
        b = ctx.db.get_player_balances(int(user_id))
        vip = f"VIP {b['vip_remaining_hours']}ч" if b["vip_active"] else "нет VIP"
        return (
            f"[{username}] Золото: {b['gold']:,} | Серебро: {b['silver']:,} | "
            f"Своб. опыт: {b['free_xp']:,} | {vip}"
        )

    if cmd == "/stats" and str(user_id).isdigit():
        det = ctx.db.get_player_detail_admin(int(user_id))
        st = det["stats"]
        wr = round((st["wins"] / st["battles"]) * 100, 1) if st["battles"] > 0 else 0.0
        return (
            f"[{username}] Уровень: {det['player_level']} | Боёв: {st['battles']} | "
            f"Побед: {st['wins']} ({wr}%) | MMR: {st['mmr']}"
        )

    return None

"""
Built-in Server Plugin: In-Game Chat Commands (`/help`, `/online`, `/stats`, `/balance`, `/ping`, `/mode`, `/map`, `/maps`)
Runs automatically on every XMPP Global / Party / Lobby chat message!
"""

PLUGIN_META = {
    "name": "Chat Commands (/help, /mode, /map, /maps, /online, /stats, /balance)",
    "version": "1.1",
    "author": "TWA Open Server",
    "description": "Живые команды в игровом чате: выбор режима (/mode), выбор карты (/map, /maps), /online, /stats, /balance, /ping.",
}


def on_load(ctx):
    ctx.log("Команды игрового чата активированы (/help, /mode, /map, /maps, /online, /stats, /balance, /ping)")


def _fmt_modes(modes: list[str]) -> str:
    has_t = "territory" in modes
    has_c = "annihilation" in modes
    if has_t and has_c:
        return "Территория + Классика (случайно)"
    if has_t:
        return "Территория (респавн и точки)"
    return "Классика (1 жизнь / захват базы)"


def on_chat_message(ctx, user_id, username, room_jid, text):
    raw = (text or "").strip()
    if not raw.startswith("/"):
        return None
    parts = raw.split(None, 1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/help":
        return (
            "Команды: /mode [territory|classic|all] — режим боя | "
            "/map <имя|random> — выбор карты | /maps — список 16 карт | "
            "/online | /stats | /balance | /ping"
        )

    if cmd == "/ping":
        return f"Pong! Игрок {username} (#{user_id}) на связи."

    if cmd == "/online":
        xmpp = ctx.app.get("xmpp") if ctx.app else None
        online = len(xmpp.online_user_ids()) if xmpp else 0
        mm = ctx.app.get("matchmaker") if ctx.app else None
        q = mm.get_queue_counts()["players"] if mm else 0
        return f"Онлайн на сервере: {online} | В очереди: {q}"

    if cmd == "/maps":
        from server.maps_catalog import get_public_maps_payload

        items = get_public_maps_payload()
        names = ", ".join(f"{m['name_ru']} ({m['key']})" for m in items)
        return f"Доступно {len(items)} карт (случайно: /map random): {names}"

    if cmd == "/mode" and str(user_id).isdigit():
        from server.maps_catalog import map_display_name

        uid_i = int(user_id)
        if not arg:
            p = ctx.db.get_match_prefs(uid_i)
            return f"Текущий режим: {_fmt_modes(p['modes'])} | Карта: {map_display_name(p['map'], 'ru')}"
        a = arg.lower()
        if a in ("territory", "terr", "t", "территория", "тер", "респавн"):
            p = ctx.db.set_match_prefs(uid_i, modes=["territory"])
        elif a in ("classic", "annihilation", "annih", "c", "a", "классика", "кл", "уничтожение"):
            p = ctx.db.set_match_prefs(uid_i, modes=["annihilation"])
        elif a in ("all", "both", "random", "auto", "все", "оба", "случайно"):
            p = ctx.db.set_match_prefs(uid_i, modes=["territory", "annihilation"])
        else:
            return "Использование: /mode territory | classic | all"
        return f"Режим обновлён: {_fmt_modes(p['modes'])} | Карта: {map_display_name(p['map'], 'ru')}"

    if cmd == "/map" and str(user_id).isdigit():
        from server.maps_catalog import map_display_name, normalize_preferred_map

        uid_i = int(user_id)
        if not arg:
            p = ctx.db.get_match_prefs(uid_i)
            return f"Текущая карта: {map_display_name(p['map'], 'ru')} ({p['map']}). Введите /map <название> или /map random"
        norm = normalize_preferred_map(arg)
        if norm == "random" and arg.lower() not in ("random", "any", "all", "auto", "случайная", "случайно", "любая", "рандом"):
            return f"Карта '{arg}' не найдена. Введите /maps чтобы увидеть список всех 16 карт."
        p = ctx.db.set_match_prefs(uid_i, preferred_map=norm)
        return f"Карта выбрана: {map_display_name(p['map'], 'ru')} ({p['map']}) | Режим: {_fmt_modes(p['modes'])}"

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

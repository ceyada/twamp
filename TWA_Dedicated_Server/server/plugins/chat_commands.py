"""
Built-in Server Plugin: In-Game Chat Commands (`/help`, `/mode`, `/map`, `/maps`, `/online`, `/stats`, `/balance`, `/ping`)
Runs automatically on every XMPP Global / Party / Lobby chat message!
"""

PLUGIN_META = {
    "name": "Chat Commands (/help, /mode, /map, /maps, /online, /stats, /balance)",
    "version": "1.2",
    "author": "TWA Open Server",
    "description": "Живые команды в игровом чате: выбор режима (/mode), мульти-выбор карт (/map, /maps), /online, /stats, /balance, /ping.",
}


def on_load(ctx):
    ctx.log("Команды игрового чата активированы (/help, /mode, /map, /maps, /online, /stats, /balance, /ping)")


def _fmt_modes(modes: list[str]) -> str:
    has_t = "territory" in modes
    has_c = "annihilation" in modes
    if has_t and has_c:
        return "Территория + Классика"
    if has_t:
        return "Территория (респавн)"
    return "Классика (1 жизнь)"


def _fmt_maps(prefs: dict) -> str:
    from server.maps_catalog import map_display_name

    if prefs.get("all_maps"):
        return f"Все ({len(prefs.get('maps', []))})"
    ml = prefs.get("maps") or []
    if len(ml) <= 4:
        return ", ".join(map_display_name(k, "ru") for k in ml)
    return f"{len(ml)} карт: " + ", ".join(map_display_name(k, "ru") for k in ml[:3]) + "…"


def on_chat_message(ctx, user_id, username, room_jid, text):
    raw = (text or "").strip()
    if not raw.startswith("/"):
        return None
    parts = raw.split(None, 1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/help":
        return (
            "Команды: /mode [territory|classic|all] — режим | "
            "/map <карта1, карта2 | +карта | -карта | all> — фильтр карт | "
            "/maps — список 16 карт | /online | /stats | /balance | /ping"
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
        return f"Доступно {len(items)} карт (/map all или /map оазис, чанбань): {names}"

    if cmd == "/mode" and str(user_id).isdigit():
        uid_i = int(user_id)
        if not arg:
            p = ctx.db.get_match_prefs(uid_i)
            return f"Режим: {_fmt_modes(p['modes'])} | Карты: {_fmt_maps(p)}"
        a = arg.lower()
        if a in ("territory", "terr", "t", "территория", "тер", "респавн"):
            p = ctx.db.set_match_prefs(uid_i, modes=["territory"])
        elif a in ("classic", "annihilation", "annih", "c", "a", "классика", "кл", "уничтожение"):
            p = ctx.db.set_match_prefs(uid_i, modes=["annihilation"])
        elif a in ("all", "both", "random", "auto", "все", "оба", "случайно"):
            p = ctx.db.set_match_prefs(uid_i, modes=["territory", "annihilation"])
        else:
            return "Использование: /mode territory | classic | all"
        mm = ctx.app.get("matchmaker") if ctx.app else None
        if mm and hasattr(mm, "update_user_ticket_prefs"):
            mm.update_user_ticket_prefs(str(uid_i), p["modes"], p["maps"])
        return f"Режим обновлён: {_fmt_modes(p['modes'])} | Карты: {_fmt_maps(p)}"

    if cmd == "/map" and str(user_id).isdigit():
        from server.maps_catalog import normalize_preferred_map

        uid_i = int(user_id)
        cur = ctx.db.get_match_prefs(uid_i)
        if not arg:
            return f"Фильтр карт: {_fmt_maps(cur)}. Пример: /map оазис, чанбань | /map +везувий | /map -рубикон | /map all"

        low = arg.lower().strip()
        if low in ("all", "random", "any", "auto", "все", "случайная", "случайно", "любая", "рандом"):
            p = ctx.db.set_match_prefs(uid_i, preferred_map="random")
        elif low.startswith("+") or low.startswith("-"):
            op = low[0]
            target = normalize_preferred_map(low[1:].strip())
            if target == "random":
                return f"Карта '{arg[1:].strip()}' не найдена. Введите /maps"
            cur_set = list(cur["maps"])
            if op == "+" and target not in cur_set:
                cur_set.append(target)
            elif op == "-" and target in cur_set:
                if len(cur_set) <= 1:
                    return "Нельзя снять последнюю карту! Оставьте хотя бы 1 карту или введите /map all"
                cur_set.remove(target)
            p = ctx.db.set_match_prefs(uid_i, preferred_maps=cur_set)
        else:
            tokens = [t.strip() for t in arg.replace(";", ",").split(",") if t.strip()]
            chosen = []
            for tok in tokens:
                nk = normalize_preferred_map(tok)
                if nk == "random":
                    return f"Карта '{tok}' не найдена. Введите /maps чтобы увидеть список всех 16 карт."
                if nk not in chosen:
                    chosen.append(nk)
            p = ctx.db.set_match_prefs(uid_i, preferred_maps=chosen)

        mm = ctx.app.get("matchmaker") if ctx.app else None
        if mm and hasattr(mm, "update_user_ticket_prefs"):
            mm.update_user_ticket_prefs(str(uid_i), p["modes"], p["maps"])
        return f"Карты обновлены: {_fmt_maps(p)} | Режим: {_fmt_modes(p['modes'])}"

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

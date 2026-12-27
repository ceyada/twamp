"""
Built-in Server Plugin: Welcome Gift for New Players
Automatically grants an extra starter bonus & logs every newly registered commander.
"""

PLUGIN_META = {
    "name": "Welcome Gift (подарок новичкам)",
    "version": "1.0",
    "author": "TWA Open Server",
    "description": "Выдаёт дополнительный стартовый подарок (Золото + Серебро) каждому новому аккаунту при регистрации.",
}


def on_load(ctx):
    ctx.log("Плагин приветственных подарков активен.")


def on_player_register(ctx, user):
    uid = int(user["user_id"])
    gold = int(ctx.config_data.get("bonus_gold", 250))
    silver = int(ctx.config_data.get("bonus_silver", 25000))
    if gold > 0 or silver > 0:
        ctx.grant(uid, gold=gold, silver=silver, note="Приветственный подарок новому игроку")
        ctx.log(f"Новый игрок {user.get('username')} (#{uid}) получил +{gold} Gold, +{silver} Silver")

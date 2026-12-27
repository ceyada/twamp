"""
Built-in Server Plugin: Double XP & Silver Event (2x Battle Rewards!)
Enable this plugin in Admin Panel v2 -> Plugins to instantly activate 2x battle rewards!
"""

PLUGIN_META = {
    "name": "Double XP & Silver Event (x2 награды за бой)",
    "version": "1.0",
    "author": "TWA Open Server",
    "description": "Выдаёт дополнительный бонус серебра и свободного опыта после каждого боя (ивент выходного дня x2).",
}


def on_load(ctx):
    mult = float(ctx.config_data.get("multiplier", 2.0))
    ctx.log(f"Ивент повышенных наград включён (множитель x{mult})!")


def on_battle_reward(ctx, user_id, battle_info, rewards):
    mult = max(1.0, float(ctx.config_data.get("multiplier", 2.0)))
    bonus_factor = mult - 1.0
    if bonus_factor <= 0:
        return {}

    sil_bonus = int(round((int(rewards.get("silver_cents", 0)) // 100) * bonus_factor))
    fxp_bonus = int(round((int(rewards.get("free_xp_cents", 0)) // 100) * bonus_factor))
    if sil_bonus > 0 or fxp_bonus > 0:
        ctx.grant(
            int(user_id),
            silver=sil_bonus,
            free_xp=fxp_bonus,
            note=f"Ивент x{mult} за бой",
        )
        ctx.log(f"uid={user_id} получил ивент-бонус: +{sil_bonus} Silver, +{fxp_bonus} Free XP")
    return {"silver": sil_bonus, "free_xp": fxp_bonus}

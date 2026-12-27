# Mods, Pack Builder, Python Plugins & Client Lua

> **Language:** [🇷🇺 Русский](../MODS_GUIDE.md) | **🇬🇧 English**

Total War: Arena Open Dedicated Server gives server owners **three extensible layers** for custom content and gameplay mechanics — all manageable right inside **`/admin2`**.

---

## 1. Client `.pack` Mods (SA-MP Auto-Download)

Thanks to the launcher's `game.dll` patch (`0x2da5d5` signature check bypass), `Arena.exe` natively mounts unsigned community `PFH4` / `PFH5` mod packs!

### How to Publish a `.pack` Mod
1. Open `/admin2` -> **Mods & Content**.
2. Drag-and-drop any `.pack` file (up to 256 MB) OR create one directly in-browser with the **Mod Builder**.
3. Use the **Online Pack Inspector** (`Inspect`) to browse internal files of both plain and encrypted `PFH4`/`PFH5` packs.
4. Toggle mods enabled/disabled at any time.

### What Happens on the Player's PC
When a player clicks **▶ PLAY** in `TWA_Launcher.exe`:
1. The Launcher queries `GET /api/mods/manifest`.
2. Compares SHA-256 checksums for every enabled mod.
3. Downloads missing or updated `.pack` files into `<game_dir>/data/srvmod_<server>_<filename>`.
4. Mounts them cleanly in `User.script.txt` via `mod "<filename>";`.

> **In-Game Localization Packs:** The Launcher also bundles an open-source Russian UI localization pack (`twa_loc_ru.pack`, built with `TWA_Launcher/tools/build_ru_loc_pack.py` from `tools/ru_dictionary.json`). You can fork `ru_dictionary.json` to create packs for any language (German, Polish, Spanish, French, etc.)!

---

## 2. Server-Side Python Plugins (`server/plugins/`)

Manage, create, edit, enable/disable, and **hot-reload** Python plugins live in `/admin2` -> **Plugins & Scripts** without restarting the server!

### Included Starter Plugins
- `chat_commands.py` — adds live XMPP chat commands (`/help`, `/online`, `/ping`, `/stats`, `/vip`).
- `weekend_double_xp.py` — grants 2× battle XP/Silver on weekends (configurable multiplier).
- `welcome_gift.py` — grants a bonus welcome gift on new account registration.

### Available Plugin Hooks
```python
PLUGIN_META = {
    "name": "My Custom Plugin",
    "version": "1.0",
    "author": "Admin",
    "description": "Custom server rules and chat commands",
}

def on_load(ctx):
    ctx.log("Plugin loaded!")

def on_unload(ctx):
    pass

def on_player_register(ctx, user):
    pass

def on_player_login(ctx, user):
    pass

def on_event_after(ctx, uid, events, res):
    pass

def on_battle_reward(ctx, uid, battle, rewards):
    # Modify rewards dict in-place (e.g., double XP event)
    return rewards

def on_chat_message(ctx, uid, user, room, text):
    if text.strip().lower() == "/roll":
        import random
        ctx.broadcast(f"{user} rolled {random.randint(1, 100)}!", sender="SYSTEM")
```

### Plugin Context (`ctx`) Helpers
- `ctx.log(msg)` — prints to the live Plugin Console in `/admin2` and `server.log`.
- `ctx.db` — full access to SQLite database methods (`grant_player_rewards`, `get_account_by_id`, etc.).
- `ctx.broadcast(text, sender="SERVER")` — sends an XMPP message to all connected players.
- `ctx.send_system_message(uid, text, sender="SYSTEM")` — sends a direct message to one online player.
- `ctx.config` — plugin's saved JSON configuration dict.

---

## 3. Client Frontend Lua Script (`twa_mod.lua`)

In `/admin2` -> **Plugins & Scripts -> Client Lua Script**, you can customize `twa_mod.lua` (executed inside `Arena.exe`'s Lua VM via `twa_mod.dll`) and toggle **Publish to players via Launcher**.
When enabled, `TWA_Launcher.exe` syncs it via SHA-256 (automatically backing up the default `twa_mod.lua.default` and restoring it if you later disable custom Lua!).

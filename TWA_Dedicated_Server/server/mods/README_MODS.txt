Total War: Arena — Community Server Mods Directory (`server/mods/`)
====================================================================

How to host custom mods / custom content for all players joining your server:

1. Upload `.pack` mods directly through the Control Center (`/admin2` -> Mods & Pack Builder),
   OR place Total War `.pack` files directly into this folder (`server/mods/`).
   Filenames should contain only letters, digits, underscores, hyphens, and `.pack`
   (for example: `balance_overhaul.pack`, `custom_skins_v1.pack`).

2. You can also build new PFH5 (`type=3` mod) `.pack` archives right in `/admin2`
   and inspect existing `PFH4`/`PFH5` packs (both plain and encrypted).

3. Optional metadata in `mods_manifest.json` (managed automatically by `/admin2`):
   {
     "balance_overhaul.pack": {
       "version": "1.2",
       "required": true,
       "enabled": true,
       "description": "Custom unit balance and Tier 1-10 tweaks"
     }
   }

4. Every player connecting through `TWA_Launcher.exe` automatically:
     - Fetches `GET /api/mods/manifest`
     - Verifies SHA-256 checksums
     - Downloads missing/updated `.pack` files into `<Game>\data\`
     - Mounts active mods cleanly via `User.script.txt` (`mod "<name>.pack";`)
     - Optionally syncs server-side `client_twa_mod.lua` (if enabled in `/admin2` -> Plugins & Scripts)

See `docs/MODS_GUIDE.md` for full documentation on `.pack` mods, Python server plugins, and client Lua scripts.

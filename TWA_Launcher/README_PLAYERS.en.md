# Total War: Arena — Open Multiplayer Launcher (Player Guide)

> **Language:** [🇷🇺 Русский](README_PLAYERS.md) | **🇬🇧 English**

Welcome to the open-source **Total War: Arena** community multiplayer launcher (`TWA_Launcher.exe`) and setup wizard (`TWA_Installer.exe`)! Connect to any community server (or your own local server) just like SA-MP.

---

## 1. First-Time Installation (`TWA_Installer.exe`)

1. Run **`TWA_Installer.exe`** (or `Run_Installer.bat` if running from Python source).
2. Choose your preferred **Launcher Language** (**Русский** or **English**) and **In-Game Language** (**Русский (RU)** or **English (EN)**) right in the installer — you can change both anytime later inside the Launcher.
3. Wait a few seconds for **Auto-Find** to locate your `Total War: Arena` installation (`Arena.exe`), or click **Browse...** to select it manually.
4. Enter a starting server address (default `127.0.0.1:8000` for local testing, or any community server `IP:Port`).
5. Click **INSTALL & CONFIGURE**:
   - Safely backs up vanilla files (`game.dll.orig.bak`, etc.) before applying the verified SHA-256 multiplayer patch (removes NetEase SDK, enables built-in voice chat, friends/chat, and unlocks community `.pack` mod loading).
   - Installs the built-in open-source Russian UI localization pack (`data/twa_loc_ru.pack`) without modifying `local_en.pack`.
   - Creates Desktop and Start Menu shortcuts.
6. Click **▶ LAUNCH LAUNCHER**.

> You can restore your original vanilla game files in 1 click anytime via **Restore Vanilla (.orig.bak)**.

---

## 2. Connecting to Servers (`TWA_Launcher.exe`)

### Header Controls
- **`RU | EN`** — instantly switches the Launcher UI between Russian and English (saved automatically).
- **`Game: RU` / `Game: EN`** — shows the currently active in-game language; click to open Client & Language settings.
- **Client status pill** (`✓ Client ready`) & **Account pill** (`Username • VIP`).

### Tab 1: Servers
- **3 SA-MP-style sub-tabs:**
  - **★ Favorites** — your saved servers (+ **+ Add IP** to enter any `IP:Port` manually).
  - **🌐 Internet (Beacon)** — automatically discovers live servers worldwide via the free decentralized P2P BitTorrent Mainline DHT beacon (zero central server) + optional `community_servers.json` registry. Click **★ Add to Favorites** to bookmark any server.
  - **📡 Local Network (LAN)** — instantly finds servers running on this PC, LAN, Hamachi, or Radmin VPN (`UDP 55566`).
- **Access column (`🔓 Open` / `🔒 Locked`):** instantly shows whether a server is public or password-protected. Joining a locked server prompts for the password and remembers it cleanly per server.
- **Live Auto-Refresh:** Server status, access, online count, ping (ms), VIP bonus, and mod count refresh automatically every **20 seconds** (`Off / 10s–60s`), or click **`↻ Refresh`** anytime.
- **★ Web Store** opens the selected server's store (`/shop`) in your chosen language.
- **Promo Code** lets you redeem server gift codes right from the Launcher.

### Tab 2: Account & VIP
- Accounts are stored per server. Pick a server, enter a username and password (min 3 characters), and click **Create Account** or **Sign In**.
- View your live **Gold**, **Silver**, **Free XP**, and **VIP** status.

### Tab 3: Client, Language & Mods
- **Client Patcher:** Verify file status, patch in 1 click, or restore vanilla backups.
- **In-Game Client Language:** Switch freely between **Russian (RU)** and **English (EN)**:
  - **Russian (RU)** mounts `twa_loc_ru.pack` cleanly via `User.script.txt` (your original `local_en.pack` is never altered!).
  - **English (EN)** launches the pure original English client.
  - **Import custom `local_ru.pack`...** lets you import an external community localization `.pack` file (e.g. from archived clients) while keeping 1-click RU/EN switching.
- **Server Mods:** Displays all `.pack` mods hosted by the selected server. When you click **▶ PLAY**, the Launcher automatically downloads missing/updated mods with SHA-256 verification and mounts them cleanly.

---

## 3. Troubleshooting

- **Server shows Offline:** Check that the Dedicated Server is running and TCP port `8000` is allowed through the host firewall.
- **Session expired:** If a server administrator reset the database, simply sign in or register again on the **Account & VIP** tab.
- **Game client build mismatch:** The binary patch targets Total War: Arena NetEase build `35732`. If you previously used an older version of our patch, click **Patch Client in 1 Click** — the patcher automatically upgrades your client to the latest revision.
- **Building from source:** Run `build_exe.bat` (requires Python 3.10+ and `pip install pyinstaller`) to compile fresh standalone `TWA_Launcher.exe` and `TWA_Installer.exe` binaries.

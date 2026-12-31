"""
Total War: Arena — Open Multiplayer Launcher (SA-MP Community Edition)
(`launcher/launcher_gui.py`)

Features:
  - Imperial dark-gold high-DPI Roman interface with custom shield icon
  - Instant Russian (default) / English language switcher in header (persisted in config.json)
  - Tab 1 (Servers):
      * SA-MP-style sub-tabs: Favorites | Internet (Zero-Cost P2P DHT Beacon + Registry) | LAN (UDP Broadcast)
      * Access lock column (`🔓 Open` / `🔒 Locked`) + per-server password prompt & remember
      * Manual Refresh button + configurable periodic auto-refresh (default 20s)
      * Add/Remove servers, 1-click Add to Favorites, Web Store (`/shop`), Promo Code, 1-click PLAY
  - Tab 2 (Account & VIP): Per-server Login / Register (with server password enforcement), live balances & VIP
  - Tab 3 (Client, Language & Mods): Auto-Finder, 1-click Patch / Restore Vanilla, In-Game Language Switcher
    (Russian RU / English EN + custom local_ru.pack import), and active server `.pack` mods viewer
"""

import json
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import urllib.error
import urllib.request
import webbrowser

if not getattr(sys, "frozen", False):
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)

from launcher.beacon_client import (
    DEFAULT_BEACON_MARKER,
    discover_internet_candidates,
    discover_lan_servers,
)
from launcher.game_patcher import (
    COMPANION_FILES,
    apply_client_patch,
    find_game_installations,
    inspect_client_patch_status,
    inspect_game_localization,
    install_external_ru_pack,
    is_valid_game_dir,
    remove_external_ru_pack,
    restore_vanilla_backup,
)
from launcher.i18n import normalize_lang, t
from launcher.paths import (
    apply_dark_titlebar,
    enable_high_dpi,
    get_icon_path,
    load_launcher_config,
    load_server_history,
    load_server_passwords,
    load_servers,
    load_sessions,
    save_launcher_config,
    save_server_history,
    save_server_passwords,
    save_servers,
    save_sessions,
)
from launcher.process_manager import launch_arena_client, sync_server_mods
from launcher.updater import (
    APP_VERSION,
    DEFAULT_GITHUB_REPO,
    check_github_release,
    cleanup_old_update_artifacts,
    download_and_install_launcher_update,
)

# Imperial Obsidian & Burnished Gold Palette
BG_DARK = "#0c0f15"
BG_PANEL = "#141923"
BG_CARD = "#1b212e"
BG_HOVER = "#252e40"
BG_INPUT = "#0a0d13"
GOLD = "#d4af37"
GOLD_LIGHT = "#f3d26a"
TEXT_MAIN = "#f0ece2"
TEXT_MUTED = "#8f9bb0"
OK_GREEN = "#38c172"
WARN_AMBER = "#e6a23c"
ERR_RED = "#e05656"
BORDER = "#2a3244"

AUTO_REFRESH_CHOICES = (0, 10, 15, 20, 30, 60)

DEFAULT_BATTLE_MAPS: list[dict] = [
    {"key": "rubicon", "name_ru": "Рубикон", "name_en": "Rubicon", "name_es": "Rubicón", "hidden_unlock": False},
    {"key": "oasis", "name_ru": "Оазис", "name_en": "Oasis", "name_es": "Oasis", "hidden_unlock": True},
    {"key": "changban", "name_ru": "Чанбань", "name_en": "Changban", "name_es": "Changban", "hidden_unlock": True},
    {"key": "vesuvius", "name_ru": "Везувий", "name_en": "Vesuvius", "name_es": "Vesubio", "hidden_unlock": True},
    {"key": "mycale", "name_ru": "Микале", "name_en": "Mycale", "name_es": "Mícala", "hidden_unlock": True},
    {"key": "salernum", "name_ru": "Салернум", "name_en": "Salernum", "name_es": "Salerno", "hidden_unlock": False},
    {"key": "alps", "name_ru": "Альпы", "name_en": "Alps", "name_es": "Alpes", "hidden_unlock": False},
    {"key": "thermopylae", "name_ru": "Фермопилы", "name_en": "Thermopylae", "name_es": "Termópilas", "hidden_unlock": False},
    {"key": "marathon", "name_ru": "Марафон", "name_en": "Marathon", "name_es": "Maratón", "hidden_unlock": False},
    {"key": "teutoburg_forest", "name_ru": "Тевтобургский лес", "name_en": "Teutoburg Forest", "name_es": "Bosque de Teutoburgo", "hidden_unlock": False},
    {"key": "capitoline_hill", "name_ru": "Капитолийский холм", "name_en": "Capitoline Hill", "name_es": "Colina Capitolina", "hidden_unlock": False},
    {"key": "capua", "name_ru": "Капуя", "name_en": "Capua", "name_es": "Capua", "hidden_unlock": False},
    {"key": "gergovia", "name_ru": "Герговия", "name_en": "Gergovia", "name_es": "Gergovia", "hidden_unlock": False},
    {"key": "germania", "name_ru": "Германия", "name_en": "Germania", "name_es": "Germania", "hidden_unlock": False},
    {"key": "hadrians_wall", "name_ru": "Вал Адриана", "name_en": "Hadrian's Wall", "name_es": "Muro de Adriano", "hidden_unlock": False},
    {"key": "passage_of_augustus", "name_ru": "Перевал Августа", "name_en": "Passage of Augustus", "name_es": "Paso de Augusto", "hidden_unlock": False},
]

MODE_PRESETS: list[tuple[str, list[str], str]] = [
    ("both", ["territory", "annihilation"], "pref_mode_both"),
    ("territory", ["territory"], "pref_mode_territory"),
    ("classic", ["annihilation"], "pref_mode_classic"),
]


def http_json(url: str, method: str = "GET", payload: dict | None = None, headers: dict | None = None, timeout: float = 4.0) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = {"User-Agent": "TWALauncher/3.2"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", errors="replace")
            return r.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as he:
        body = he.read().decode("utf-8", errors="replace")
        try:
            return he.code, json.loads(body)
        except Exception:
            return he.code, {"status": "error", "message": body or str(he)}
    except Exception as ex:
        return 0, {"status": "error", "message": str(ex)}


class TWALauncherApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        cleanup_old_update_artifacts()
        self.cfg = load_launcher_config()
        self.lang = normalize_lang(self.cfg.get("language", "ru"))
        self.game_lang = normalize_lang(self.cfg.get("game_language", "ru"))
        self.beacon_marker = str(self.cfg.get("beacon_marker") or DEFAULT_BEACON_MARKER)
        self.auto_refresh_sec = int(self.cfg.get("auto_refresh_sec", 20))
        if self.auto_refresh_sec not in AUTO_REFRESH_CHOICES:
            self.auto_refresh_sec = 20

        self.root.title(self._t("app_title_launcher"))
        self.root.geometry("1240x800")
        self.root.minsize(1060, 700)
        self.root.configure(bg=BG_DARK)

        ico = get_icon_path()
        if ico:
            try:
                self.root.iconbitmap(ico)
            except Exception:
                pass

        self.servers = load_servers()  # Favorites list
        self.internet_servers: list[dict] = []  # Discovered via global P2P DHT + Registry
        self.lan_servers: list[dict] = []  # Discovered via LAN UDP broadcast
        self.history_servers: list[dict] = load_server_history()  # Previously connected servers
        self.server_subtab: str = "favorites"  # 'favorites' | 'internet' | 'lan' | 'history'

        self.sessions = load_sessions()
        self.server_passwords = load_server_passwords()
        self.server_meta_cache: dict[str, dict] = {}
        self.selected_key: str | None = None
        self.current_page: str = "servers"
        self.game_dir_var = tk.StringVar(value=self.cfg.get("game_dir", ""))

        # Battle mode & multi-map filter preferences (synced live with server & in-game Lua submenu!)
        saved_modes = self.cfg.get("preferred_modes")
        if isinstance(saved_modes, list):
            clean_modes = [m for m in saved_modes if m in ("territory", "annihilation")]
        else:
            legacy_mp = str(self.cfg.get("preferred_mode_preset") or "both")
            clean_modes = ["territory"] if legacy_mp == "territory" else (["annihilation"] if legacy_mp == "classic" else ["territory", "annihilation"])
        if not clean_modes:
            clean_modes = ["territory", "annihilation"]
        self.pref_terr_var = tk.BooleanVar(value="territory" in clean_modes)
        self.pref_clas_var = tk.BooleanVar(value="annihilation" in clean_modes)

        all_def_keys = [m["key"] for m in DEFAULT_BATTLE_MAPS]
        saved_maps = self.cfg.get("preferred_maps")
        if isinstance(saved_maps, list) and saved_maps:
            self.pref_maps_selected: list[str] = [k for k in saved_maps if k in all_def_keys] or list(all_def_keys)
        else:
            legacy_m = str(self.cfg.get("preferred_map") or "random")
            self.pref_maps_selected = [legacy_m] if legacy_m in all_def_keys else list(all_def_keys)

        # Safe periodic auto-refresh, beacon & GitHub updater state
        self._auto_timer_id: str | None = None
        self._refresh_in_flight: int = 0
        self._beacon_scanning: bool = False
        self._last_dht_scan_at: float = 0.0
        self._is_launching: bool = False
        self._closed: bool = False
        self._last_refresh_ts: str = ""

        self.auto_check_updates_var = tk.BooleanVar(value=bool(self.cfg.get("auto_check_updates", True)))
        self.auto_download_updates_var = tk.BooleanVar(value=bool(self.cfg.get("auto_download_updates", False)))
        self._update_info: dict | None = None
        self._update_busy: bool = False

        self._configure_ttk_styles()
        self._build_header()
        self._build_footer()
        self._build_nav_and_pages()
        self._apply_translations()
        apply_dark_titlebar(self.root)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        if not is_valid_game_dir(self.game_dir_var.get()):
            self._auto_find_game_async(silent=True)
        else:
            self._refresh_client_status()

        self._populate_server_table()
        self._select_initial_server()
        self._refresh_active_list(manual=True)
        self._schedule_auto_refresh()
        if self.auto_check_updates_var.get():
            self.root.after(1200, lambda: self._check_github_updates_async(startup=True))

    def _t(self, key: str, **kwargs) -> str:
        return t(self.lang, key, **kwargs)

    def _on_close(self):
        self._closed = True
        if self._auto_timer_id:
            try:
                self.root.after_cancel(self._auto_timer_id)
            except Exception:
                pass
            self._auto_timer_id = None
        self.root.destroy()

    def _configure_ttk_styles(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure(
            "TWA.Treeview",
            background=BG_PANEL,
            foreground=TEXT_MAIN,
            fieldbackground=BG_PANEL,
            bordercolor=BORDER,
            rowheight=38,
            font=("Segoe UI", 10),
        )
        st.configure(
            "TWA.Treeview.Heading",
            background=BG_CARD,
            foreground=GOLD_LIGHT,
            relief="flat",
            font=("Segoe UI", 10, "bold"),
            padding=(8, 7),
        )
        st.map(
            "TWA.Treeview",
            background=[("selected", "#2a2414")],
            foreground=[("selected", GOLD_LIGHT)],
        )
        st.map("TWA.Treeview.Heading", background=[("active", BG_HOVER)])
        st.configure(
            "TWA.TCombobox",
            fieldbackground=BG_INPUT,
            background=BG_CARD,
            foreground=TEXT_MAIN,
            bordercolor=BORDER,
            arrowcolor=GOLD,
        )
        st.map(
            "TWA.TCombobox",
            fieldbackground=[("readonly", BG_INPUT)],
            selectbackground=[("readonly", BG_CARD)],
            selectforeground=[("readonly", TEXT_MAIN)],
        )

    # ------------------------------------------------------------------
    # Header Bar
    # ------------------------------------------------------------------
    def _build_header(self):
        hdr = tk.Frame(self.root, bg=BG_PANEL)
        hdr.pack(fill="x", side="top")
        tk.Frame(self.root, bg=GOLD, height=2).pack(fill="x", side="top")

        h_in = tk.Frame(hdr, bg=BG_PANEL)
        h_in.pack(fill="x", padx=24, pady=14)

        left = tk.Frame(h_in, bg=BG_PANEL)
        left.pack(side="left")
        tk.Label(left, text="TOTAL WAR: ARENA", font=("Segoe UI", 17, "bold"), bg=BG_PANEL, fg=GOLD_LIGHT).pack(anchor="w")
        self.hdr_sub_lbl = tk.Label(left, font=("Segoe UI", 9), bg=BG_PANEL, fg=TEXT_MUTED)
        self.hdr_sub_lbl.pack(anchor="w", pady=(2, 0))

        right = tk.Frame(h_in, bg=BG_PANEL)
        right.pack(side="right", pady=4)
        self._hdr_right = right

        self.update_pill = tk.Button(
            right, command=self._on_update_pill_clicked,
            bg="#1b3a29", fg=OK_GREEN, activebackground="#245038", activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=6, cursor="hand2"
        )
        # Hidden until a newer GitHub release is detected!

        lang_wrap = tk.Frame(right, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        lang_wrap.pack(side="left", padx=(0, 10))
        self._lang_wrap = lang_wrap
        self.btn_lang_ru = tk.Button(
            lang_wrap, text="RU", command=lambda: self._set_ui_lang("ru"),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=8, pady=5, cursor="hand2"
        )
        self.btn_lang_ru.pack(side="left")
        self.btn_lang_en = tk.Button(
            lang_wrap, text="EN", command=lambda: self._set_ui_lang("en"),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=8, pady=5, cursor="hand2"
        )
        self.btn_lang_en.pack(side="left")
        self.btn_lang_es = tk.Button(
            lang_wrap, text="ES", command=lambda: self._set_ui_lang("es"),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=8, pady=5, cursor="hand2"
        )
        self.btn_lang_es.pack(side="left")

        self.glang_pill = tk.Button(
            right, command=lambda: self._switch_page("client"),
            bg=BG_CARD, fg=GOLD_LIGHT, activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=6, cursor="hand2"
        )
        self.glang_pill.pack(side="left", padx=(0, 10))

        self.patch_pill = tk.Button(
            right, command=lambda: self._switch_page("client"),
            bg=BG_CARD, fg=WARN_AMBER, activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=12, pady=6, cursor="hand2"
        )
        self.patch_pill.pack(side="left", padx=(0, 10))

        self.acc_pill = tk.Button(
            right, command=lambda: self._switch_page("account"),
            bg=BG_CARD, fg=TEXT_MAIN, activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=12, pady=6, cursor="hand2"
        )
        self.acc_pill.pack(side="left")

    # ------------------------------------------------------------------
    # Navigation Tabs & Pages
    # ------------------------------------------------------------------
    def _build_nav_and_pages(self):
        nav = tk.Frame(self.root, bg=BG_DARK)
        nav.pack(fill="x", padx=22, pady=(12, 8))

        self.nav_btns: dict[str, tk.Button] = {}
        for key in ("servers", "account", "client"):
            b = tk.Button(
                nav, command=lambda k=key: self._switch_page(k),
                bg=BG_PANEL, fg=TEXT_MUTED, activebackground=BG_HOVER, activeforeground="#fff",
                relief="flat", font=("Segoe UI", 10, "bold"), padx=16, pady=8, cursor="hand2"
            )
            b.pack(side="left", padx=(0, 8))
            self.nav_btns[key] = b

        self.pages_wrap = tk.Frame(self.root, bg=BG_DARK)
        self.pages_wrap.pack(fill="both", expand=True, padx=22, pady=(0, 10))

        self.pages: dict[str, tk.Frame] = {
            "servers": tk.Frame(self.pages_wrap, bg=BG_DARK),
            "account": tk.Frame(self.pages_wrap, bg=BG_DARK),
            "client": tk.Frame(self.pages_wrap, bg=BG_DARK),
        }

        self._build_servers_page(self.pages["servers"])
        self._build_account_page(self.pages["account"])
        self._build_client_page(self.pages["client"])
        self._switch_page("servers")

    def _switch_page(self, key: str):
        self.current_page = key
        for k, frame in self.pages.items():
            frame.pack_forget()
            btn = self.nav_btns[k]
            if k == key:
                btn.config(bg="#262011", fg=GOLD_LIGHT, highlightbackground=GOLD, highlightthickness=1)
            else:
                btn.config(bg=BG_PANEL, fg=TEXT_MUTED, highlightthickness=0)
        self.pages[key].pack(fill="both", expand=True)
        if key == "account":
            self._render_account_page()
        elif key == "client":
            self._refresh_client_status()
            self._refresh_mods_view()

    # ------------------------------------------------------------------
    # Page 1: SA-MP Style Server Browser (Favorites / Internet Beacon / LAN)
    # ------------------------------------------------------------------
    def _build_servers_page(self, parent: tk.Frame):
        # Row 1: SA-MP Sub-Tabs (Favorites | Internet Beacon | LAN | History)
        sub_row = tk.Frame(parent, bg=BG_DARK)
        sub_row.pack(fill="x", pady=(0, 8))

        self.subtab_btns: dict[str, tk.Button] = {}
        for sk in ("favorites", "internet", "lan", "history"):
            b = tk.Button(
                sub_row, command=lambda k=sk: self._switch_server_subtab(k),
                bg=BG_PANEL, fg=TEXT_MUTED, activebackground=BG_HOVER, activeforeground="#fff",
                relief="flat", font=("Segoe UI", 9, "bold"), padx=14, pady=6, cursor="hand2"
            )
            b.pack(side="left", padx=(0, 6))
            self.subtab_btns[sk] = b

        # Row 2: Action Toolbar
        tb = tk.Frame(parent, bg=BG_DARK)
        tb.pack(fill="x", pady=(0, 8))

        def _tbtn(cmd, fg=TEXT_MAIN, bg=BG_CARD):
            b = tk.Button(
                tb, command=cmd, bg=bg, fg=fg,
                activebackground=BG_HOVER, activeforeground="#fff",
                relief="flat", font=("Segoe UI", 9, "bold"), padx=11, pady=6, cursor="hand2"
            )
            b.pack(side="left", padx=(0, 6))
            return b

        self.btn_add_srv = _tbtn(self._add_server_dialog, fg=GOLD_LIGHT)
        self.btn_add_fav = _tbtn(self._add_selected_to_favorites, fg=GOLD_LIGHT, bg="#262011")
        self.btn_del_srv = _tbtn(self._delete_selected_server, fg="#e59898")
        self.btn_clear_hist = _tbtn(self._clear_history, fg="#e59898")
        self.btn_refresh_srv = _tbtn(lambda: self._refresh_active_list(manual=True), fg=TEXT_MAIN)

        ar_frame = tk.Frame(tb, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        ar_frame.pack(side="left", padx=(4, 0))
        self.auto_refresh_lbl = tk.Label(ar_frame, font=("Segoe UI", 9), bg=BG_PANEL, fg=TEXT_MUTED, padx=8)
        self.auto_refresh_lbl.pack(side="left")
        self.auto_refresh_var = tk.StringVar()
        self.auto_refresh_combo = ttk.Combobox(
            ar_frame, textvariable=self.auto_refresh_var, state="readonly",
            width=7, font=("Segoe UI", 9, "bold"), style="TWA.TCombobox"
        )
        self.auto_refresh_combo.pack(side="left", padx=(0, 4), pady=3)
        self.auto_refresh_combo.bind("<<ComboboxSelected>>", self._on_auto_refresh_changed)

        self.btn_shop = tk.Button(
            tb, command=self._open_server_shop,
            bg="#262011", fg=GOLD_LIGHT, activebackground="#3b3118", activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=13, pady=6, cursor="hand2"
        )
        self.btn_shop.pack(side="right", padx=(6, 0))
        self.btn_promo = tk.Button(
            tb, command=self._open_promo_dialog,
            bg=BG_CARD, fg=OK_GREEN, activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=13, pady=6, cursor="hand2"
        )
        self.btn_promo.pack(side="right")

        # Selected Server Info Strip + Battle Mode & Map Selector
        info = tk.Frame(parent, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        info.pack(fill="x", side="bottom", pady=(10, 0))
        i_in = tk.Frame(info, bg=BG_PANEL)
        i_in.pack(fill="x", padx=16, pady=10)
        self.srv_title_lbl = tk.Label(i_in, font=("Segoe UI", 11, "bold"), bg=BG_PANEL, fg=GOLD_LIGHT, anchor="w")
        self.srv_title_lbl.pack(fill="x")
        self.srv_motd_lbl = tk.Label(i_in, font=("Segoe UI", 10), bg=BG_PANEL, fg=TEXT_MUTED, anchor="w")
        self.srv_motd_lbl.pack(fill="x", pady=(2, 6))

        prefs_row = tk.Frame(i_in, bg=BG_PANEL)
        prefs_row.pack(fill="x")
        self.pref_mode_lbl = tk.Label(prefs_row, font=("Segoe UI", 9, "bold"), bg=BG_PANEL, fg=TEXT_MAIN)
        self.pref_mode_lbl.pack(side="left", padx=(0, 6))
        self.chk_pref_terr = tk.Checkbutton(
            prefs_row, variable=self.pref_terr_var, command=lambda: self._on_mode_chk_toggled("territory"),
            bg=BG_PANEL, fg=GOLD_LIGHT, selectcolor=BG_INPUT, activebackground=BG_PANEL, activeforeground=GOLD_LIGHT,
            font=("Segoe UI", 9, "bold"), cursor="hand2", bd=0, highlightthickness=0
        )
        self.chk_pref_terr.pack(side="left", padx=(0, 10))
        self.chk_pref_clas = tk.Checkbutton(
            prefs_row, variable=self.pref_clas_var, command=lambda: self._on_mode_chk_toggled("annihilation"),
            bg=BG_PANEL, fg=GOLD_LIGHT, selectcolor=BG_INPUT, activebackground=BG_PANEL, activeforeground=GOLD_LIGHT,
            font=("Segoe UI", 9, "bold"), cursor="hand2", bd=0, highlightthickness=0
        )
        self.chk_pref_clas.pack(side="left", padx=(0, 18))

        self.pref_map_lbl = tk.Label(prefs_row, font=("Segoe UI", 9, "bold"), bg=BG_PANEL, fg=TEXT_MAIN)
        self.pref_map_lbl.pack(side="left", padx=(0, 6))
        self.btn_pref_maps = tk.Button(
            prefs_row, command=self._open_map_filter_dialog,
            bg=BG_CARD, fg=GOLD_LIGHT, activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=12, pady=3, cursor="hand2",
            highlightbackground=BORDER, highlightthickness=1
        )
        self.btn_pref_maps.pack(side="left")

        # Server Table (includes Access lock column!)
        tbl_wrap = tk.Frame(parent, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        tbl_wrap.pack(fill="both", expand=True)

        cols = ("status", "access", "name", "addr", "online", "ping", "vip", "mods")
        self.tree = ttk.Treeview(tbl_wrap, columns=cols, show="headings", style="TWA.Treeview", selectmode="browse")
        col_specs = [
            ("status", 98, "center"),
            ("access", 112, "center"),
            ("name", 310, "w"),
            ("addr", 170, "w"),
            ("online", 90, "center"),
            ("ping", 84, "center"),
            ("vip", 95, "center"),
            ("mods", 70, "center"),
        ]
        for cid, w, anc in col_specs:
            self.tree.column(cid, width=w, anchor=anc, stretch=(cid == "name"))

        ysb = ttk.Scrollbar(tbl_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_server_selected)
        self.tree.bind("<Double-1>", lambda _e: self._on_play_clicked())

        self._style_server_subtabs()

    def _style_server_subtabs(self):
        for k, b in self.subtab_btns.items():
            if k == self.server_subtab:
                b.config(bg="#262011", fg=GOLD_LIGHT, highlightbackground=GOLD, highlightthickness=1)
            else:
                b.config(bg=BG_PANEL, fg=TEXT_MUTED, highlightthickness=0)
        # Contextual action buttons per sub-tab
        self.btn_add_fav.pack_forget()
        self.btn_del_srv.pack_forget()
        self.btn_clear_hist.pack_forget()
        if self.server_subtab == "favorites":
            self.btn_del_srv.pack(side="left", padx=(0, 6), after=self.btn_add_srv)
        elif self.server_subtab == "history":
            self.btn_add_fav.pack(side="left", padx=(0, 6), after=self.btn_add_srv)
            self.btn_clear_hist.pack(side="left", padx=(0, 6), after=self.btn_add_fav)
        else:
            self.btn_add_fav.pack(side="left", padx=(0, 6), after=self.btn_add_srv)

    def _switch_server_subtab(self, subtab: str):
        self.server_subtab = subtab
        self._style_server_subtabs()
        self._populate_server_table()
        self._update_selected_banner()
        if subtab == "internet":
            self._scan_internet_beacon(force=True)
        elif subtab == "lan":
            self._scan_lan_beacon()
        elif subtab == "history":
            if self.history_servers:
                self._ping_server_list(self.history_servers, manual=True)
            elif not self._is_launching:
                self.status_bar.config(text=self._t("history_empty_status"), fg=TEXT_MUTED)
        else:
            self._refresh_favorites_servers(manual=False)

    def _active_server_list(self) -> list[dict]:
        if self.server_subtab == "internet":
            return self.internet_servers
        if self.server_subtab == "lan":
            return self.lan_servers
        if self.server_subtab == "history":
            return self.history_servers
        return self.servers

    # ------------------------------------------------------------------
    # Page 2: Account & VIP Balance
    # ------------------------------------------------------------------
    def _build_account_page(self, parent: tk.Frame):
        self.acc_container = tk.Frame(parent, bg=BG_DARK)
        self.acc_container.pack(fill="both", expand=True)

    def _render_account_page(self):
        for w in self.acc_container.winfo_children():
            w.destroy()

        srv = self._get_selected_server()
        if not srv:
            tk.Label(self.acc_container, text=self._t("acc_select_srv"), font=("Segoe UI", 11), bg=BG_DARK, fg=TEXT_MUTED).pack(pady=40)
            return

        skey = f"{srv['ip']}:{srv['port']}"
        sess = self.sessions.get(skey)
        meta = self.server_meta_cache.get(skey) or {}
        lock_badge = f"  •  {self._t('access_locked')}" if meta.get("password_protected") else f"  •  {self._t('access_open')}"

        top = tk.Frame(self.acc_container, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        top.pack(fill="x", pady=(0, 14))
        top_in = tk.Frame(top, bg=BG_PANEL)
        top_in.pack(fill="x", padx=16, pady=12)
        tk.Label(
            top_in, text=self._t("acc_for_srv", name=srv["name"], skey=skey) + lock_badge,
            font=("Segoe UI", 11, "bold"), bg=BG_PANEL, fg=GOLD_LIGHT
        ).pack(side="left")
        if meta.get("password_protected"):
            tk.Button(
                top_in, text=self._t("srv_pw_cleared_btn"),
                command=lambda: self._prompt_and_verify_password(srv, force_prompt=True),
                bg=BG_CARD, fg=WARN_AMBER, relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=4, cursor="hand2"
            ).pack(side="right")

        if sess and sess.get("token"):
            card = tk.Frame(self.acc_container, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
            card.pack(fill="x")
            ci = tk.Frame(card, bg=BG_PANEL)
            ci.pack(fill="x", padx=20, pady=18)

            tk.Label(
                ci,
                text=self._t("acc_commander", username=sess.get("username"), uid=sess.get("user_id")),
                font=("Segoe UI", 14, "bold"), bg=BG_PANEL, fg="#fff"
            ).pack(anchor="w")

            bal = sess.get("balances") or {}
            vip = sess.get("vip") or {}
            vip_txt = (
                self._t("acc_vip_active", h=vip.get("remaining_hours", 0))
                if vip.get("active")
                else self._t("acc_vip_inactive")
            )

            grid = tk.Frame(ci, bg=BG_PANEL)
            grid.pack(fill="x", pady=(14, 16))
            for title, val, clr in (
                (self._t("acc_gold"), f"{int(bal.get('gold', 0)):,}".replace(",", " "), GOLD_LIGHT),
                (self._t("acc_silver"), f"{int(bal.get('silver', 0)):,}".replace(",", " "), "#d8e0ef"),
                (self._t("acc_fxp"), f"{int(bal.get('free_xp', 0)):,}".replace(",", " "), "#8ecae6"),
                (self._t("acc_vip"), vip_txt, OK_GREEN if vip.get("active") else TEXT_MUTED),
            ):
                box = tk.Frame(grid, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
                box.pack(side="left", fill="x", expand=True, padx=(0, 10))
                tk.Label(box, text=title, font=("Segoe UI", 9, "bold"), bg=BG_CARD, fg=TEXT_MUTED).pack(anchor="w", padx=12, pady=(10, 2))
                tk.Label(box, text=val, font=("Segoe UI", 13, "bold"), bg=BG_CARD, fg=clr).pack(anchor="w", padx=12, pady=(0, 10))

            btns = tk.Frame(ci, bg=BG_PANEL)
            btns.pack(fill="x")
            tk.Button(btns, text=self._t("btn_refresh_bal"), command=self._refresh_account_balance, bg=BG_CARD, fg=TEXT_MAIN, relief="flat", font=("Segoe UI", 10, "bold"), padx=14, pady=7, cursor="hand2").pack(side="left", padx=(0, 8))
            tk.Button(btns, text=self._t("btn_redeem_promo"), command=self._open_promo_dialog, bg=BG_CARD, fg=OK_GREEN, relief="flat", font=("Segoe UI", 10, "bold"), padx=14, pady=7, cursor="hand2").pack(side="left", padx=(0, 8))
            tk.Button(btns, text=self._t("btn_topup"), command=self._open_server_shop, bg="#262011", fg=GOLD_LIGHT, relief="flat", font=("Segoe UI", 10, "bold"), padx=14, pady=7, cursor="hand2").pack(side="left", padx=(0, 8))
            tk.Button(btns, text=self._t("btn_logout"), command=self._logout_selected, bg="#33161a", fg="#ff9999", relief="flat", font=("Segoe UI", 10), padx=14, pady=7, cursor="hand2").pack(side="right")
        else:
            card = tk.Frame(self.acc_container, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
            card.pack(anchor="w", fill="x")
            ci = tk.Frame(card, bg=BG_PANEL)
            ci.pack(padx=24, pady=20, anchor="w")

            tk.Label(ci, text=self._t("auth_title"), font=("Segoe UI", 12, "bold"), bg=BG_PANEL, fg=GOLD).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 14))
            tk.Label(ci, text=self._t("auth_user"), font=("Segoe UI", 10), bg=BG_PANEL, fg=TEXT_MAIN).grid(row=1, column=0, sticky="w", pady=6)
            self.u_entry = tk.Entry(ci, width=32, bg=BG_INPUT, fg="#fff", insertbackground=GOLD, relief="flat", highlightbackground=BORDER, highlightthickness=1, font=("Segoe UI", 11))
            self.u_entry.grid(row=1, column=1, sticky="w", padx=(14, 0), ipady=4)

            tk.Label(ci, text=self._t("auth_pass"), font=("Segoe UI", 10), bg=BG_PANEL, fg=TEXT_MAIN).grid(row=2, column=0, sticky="w", pady=6)
            self.p_entry = tk.Entry(ci, width=32, show="•", bg=BG_INPUT, fg="#fff", insertbackground=GOLD, relief="flat", highlightbackground=BORDER, highlightthickness=1, font=("Segoe UI", 11))
            self.p_entry.grid(row=2, column=1, sticky="w", padx=(14, 0), ipady=4)

            row_b = tk.Frame(ci, bg=BG_PANEL)
            row_b.grid(row=3, column=0, columnspan=2, sticky="w", pady=(16, 4))
            tk.Button(row_b, text=self._t("btn_login"), command=lambda: self._do_auth("login"), bg=GOLD, fg="#110f0a", activebackground=GOLD_LIGHT, relief="flat", font=("Segoe UI", 10, "bold"), padx=22, pady=7, cursor="hand2").pack(side="left", padx=(0, 10))
            tk.Button(row_b, text=self._t("btn_register"), command=lambda: self._do_auth("register"), bg=BG_CARD, fg=GOLD_LIGHT, activebackground=BG_HOVER, relief="flat", font=("Segoe UI", 10, "bold"), padx=18, pady=7, cursor="hand2").pack(side="left")

            self.auth_msg = tk.Label(ci, text="", font=("Segoe UI", 10), bg=BG_PANEL, fg=WARN_AMBER)
            self.auth_msg.grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))

    # ------------------------------------------------------------------
    # Page 3: Client Path, Game Language Switcher, Auto-Patcher & Mods
    # ------------------------------------------------------------------
    def _build_client_page(self, parent: tk.Frame):
        c1 = tk.Frame(parent, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        c1.pack(fill="x", pady=(0, 10))
        c1_in = tk.Frame(c1, bg=BG_PANEL)
        c1_in.pack(fill="x", padx=18, pady=12)

        self.cli_dir_lbl = tk.Label(c1_in, font=("Segoe UI", 11, "bold"), bg=BG_PANEL, fg=GOLD)
        self.cli_dir_lbl.pack(anchor="w")
        row = tk.Frame(c1_in, bg=BG_PANEL)
        row.pack(fill="x", pady=(6, 8))
        tk.Entry(row, textvariable=self.game_dir_var, bg=BG_INPUT, fg="#fff", insertbackground=GOLD, relief="flat", highlightbackground=BORDER, highlightthickness=1, font=("Segoe UI", 10)).pack(side="left", fill="x", expand=True, ipady=4)
        self.btn_autofind = tk.Button(row, command=lambda: self._auto_find_game_async(silent=False), bg=BG_CARD, fg=GOLD_LIGHT, relief="flat", font=("Segoe UI", 10, "bold"), padx=12, pady=5, cursor="hand2")
        self.btn_autofind.pack(side="left", padx=(8, 0))
        self.btn_browse = tk.Button(row, command=self._browse_game_dir, bg=BG_CARD, fg=TEXT_MAIN, relief="flat", font=("Segoe UI", 10), padx=12, pady=5, cursor="hand2")
        self.btn_browse.pack(side="left", padx=(6, 0))

        self.client_checks_frame = tk.Frame(c1_in, bg=BG_PANEL)
        self.client_checks_frame.pack(fill="x", pady=(2, 8))

        b_row = tk.Frame(c1_in, bg=BG_PANEL)
        b_row.pack(fill="x")
        self.btn_patch_1click = tk.Button(b_row, command=self._patch_client_now, bg=GOLD, fg="#12100a", activebackground=GOLD_LIGHT, relief="flat", font=("Segoe UI", 10, "bold"), padx=18, pady=6, cursor="hand2")
        self.btn_patch_1click.pack(side="left", padx=(0, 10))
        self.btn_restore_bak = tk.Button(b_row, command=self._restore_client_now, bg=BG_CARD, fg=TEXT_MUTED, relief="flat", font=("Segoe UI", 10), padx=14, pady=6, cursor="hand2")
        self.btn_restore_bak.pack(side="left")
        self.btn_open_dir = tk.Button(b_row, command=self._open_game_folder, bg=BG_CARD, fg=TEXT_MAIN, relief="flat", font=("Segoe UI", 10), padx=14, pady=6, cursor="hand2")
        self.btn_open_dir.pack(side="right")

        # Card 2: In-Game Client Language Switcher
        c_lang = tk.Frame(parent, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        c_lang.pack(fill="x", pady=(0, 10))
        cl_in = tk.Frame(c_lang, bg=BG_PANEL)
        cl_in.pack(fill="x", padx=18, pady=12)

        self.glang_title_lbl = tk.Label(cl_in, font=("Segoe UI", 11, "bold"), bg=BG_PANEL, fg=GOLD)
        self.glang_title_lbl.pack(anchor="w")
        self.glang_desc_lbl = tk.Label(cl_in, font=("Segoe UI", 9), bg=BG_PANEL, fg=TEXT_MUTED)
        self.glang_desc_lbl.pack(anchor="w", pady=(2, 8))

        gl_row = tk.Frame(cl_in, bg=BG_PANEL)
        gl_row.pack(fill="x")
        self.btn_glang_ru = tk.Button(
            gl_row, command=lambda: self._set_game_lang("ru"),
            relief="flat", font=("Segoe UI", 10, "bold"), padx=14, pady=6, cursor="hand2"
        )
        self.btn_glang_ru.pack(side="left", padx=(0, 6))
        self.btn_glang_en = tk.Button(
            gl_row, command=lambda: self._set_game_lang("en"),
            relief="flat", font=("Segoe UI", 10, "bold"), padx=14, pady=6, cursor="hand2"
        )
        self.btn_glang_en.pack(side="left", padx=(0, 6))
        self.btn_glang_es = tk.Button(
            gl_row, command=lambda: self._set_game_lang("es"),
            relief="flat", font=("Segoe UI", 10, "bold"), padx=14, pady=6, cursor="hand2"
        )
        self.btn_glang_es.pack(side="left", padx=(0, 14))

        self.btn_glang_import = tk.Button(
            gl_row, command=self._import_custom_ru_pack,
            bg=BG_CARD, fg=TEXT_MAIN, activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9), padx=12, pady=6, cursor="hand2"
        )
        self.btn_glang_import.pack(side="left", padx=(0, 8))
        self.btn_glang_reset = tk.Button(
            gl_row, command=self._reset_custom_ru_pack,
            bg=BG_CARD, fg="#e59898", activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9), padx=10, pady=6, cursor="hand2"
        )
        self.btn_glang_reset.pack(side="left")

        self.glang_status_lbl = tk.Label(cl_in, font=("Segoe UI", 9), bg=BG_PANEL, fg=OK_GREEN, anchor="w")
        self.glang_status_lbl.pack(fill="x", pady=(6, 0))

        # Card 2.5: GitHub Releases Auto-Updater
        c_upd = tk.Frame(parent, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        c_upd.pack(fill="x", pady=(0, 10))
        cu_in = tk.Frame(c_upd, bg=BG_PANEL)
        cu_in.pack(fill="x", padx=18, pady=10)

        cu_top = tk.Frame(cu_in, bg=BG_PANEL)
        cu_top.pack(fill="x")
        self.upd_title_lbl = tk.Label(cu_top, font=("Segoe UI", 11, "bold"), bg=BG_PANEL, fg=GOLD)
        self.upd_title_lbl.pack(side="left")
        self.upd_ver_lbl = tk.Label(cu_top, font=("Segoe UI", 9, "bold"), bg=BG_PANEL, fg=TEXT_MUTED)
        self.upd_ver_lbl.pack(side="right")

        cu_chks = tk.Frame(cu_in, bg=BG_PANEL)
        cu_chks.pack(fill="x", pady=(4, 6))
        self.chk_upd_auto_check = tk.Checkbutton(
            cu_chks, variable=self.auto_check_updates_var, command=self._save_updater_prefs,
            bg=BG_PANEL, fg=TEXT_MAIN, selectcolor=BG_INPUT, activebackground=BG_PANEL, activeforeground="#fff",
            font=("Segoe UI", 9), anchor="w", cursor="hand2", bd=0, highlightthickness=0
        )
        self.chk_upd_auto_check.pack(side="left", padx=(0, 18))
        self.chk_upd_auto_dl = tk.Checkbutton(
            cu_chks, variable=self.auto_download_updates_var, command=self._save_updater_prefs,
            bg=BG_PANEL, fg=TEXT_MAIN, selectcolor=BG_INPUT, activebackground=BG_PANEL, activeforeground="#fff",
            font=("Segoe UI", 9), anchor="w", cursor="hand2", bd=0, highlightthickness=0
        )
        self.chk_upd_auto_dl.pack(side="left")

        cu_bot = tk.Frame(cu_in, bg=BG_PANEL)
        cu_bot.pack(fill="x")
        self.btn_upd_check = tk.Button(
            cu_bot, command=lambda: self._check_github_updates_async(startup=False),
            bg=BG_CARD, fg=GOLD_LIGHT, activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=12, pady=5, cursor="hand2"
        )
        self.btn_upd_check.pack(side="left", padx=(0, 8))
        self.btn_upd_install = tk.Button(
            cu_bot, command=self._install_github_update_now,
            bg="#1b3a29", fg=OK_GREEN, activebackground="#245038", activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=12, pady=5, cursor="hand2", state="disabled"
        )
        self.btn_upd_install.pack(side="left", padx=(0, 8))
        self.btn_upd_gh = tk.Button(
            cu_bot, command=self._open_github_releases_page,
            bg=BG_CARD, fg=TEXT_MUTED, activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9), padx=10, pady=5, cursor="hand2"
        )
        self.btn_upd_gh.pack(side="left", padx=(0, 12))
        self.upd_status_lbl = tk.Label(cu_bot, font=("Segoe UI", 9), bg=BG_PANEL, fg=TEXT_MUTED, anchor="w")
        self.upd_status_lbl.pack(side="left", fill="x", expand=True)

        # Card 3: Server Mods
        c2 = tk.Frame(parent, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        c2.pack(fill="both", expand=True)
        c2_in = tk.Frame(c2, bg=BG_PANEL)
        c2_in.pack(fill="both", expand=True, padx=18, pady=12)
        self.mods_title_lbl = tk.Label(c2_in, font=("Segoe UI", 11, "bold"), bg=BG_PANEL, fg=GOLD)
        self.mods_title_lbl.pack(anchor="w", pady=(0, 6))
        self.mods_text = tk.Text(c2_in, bg=BG_INPUT, fg=TEXT_MAIN, font=("Consolas", 10), relief="flat", state="disabled", padx=10, pady=8)
        self.mods_text.pack(fill="both", expand=True)

    # ------------------------------------------------------------------
    # Footer Hero Play Bar
    # ------------------------------------------------------------------
    def _build_footer(self):
        foot = tk.Frame(self.root, bg=BG_PANEL)
        foot.pack(fill="x", side="bottom")
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x", side="bottom")

        fi = tk.Frame(foot, bg=BG_PANEL)
        fi.pack(fill="x", padx=24, pady=14)

        self.status_bar = tk.Label(fi, font=("Segoe UI", 10), bg=BG_PANEL, fg=TEXT_MUTED, anchor="w")
        self.status_bar.pack(side="left", fill="x", expand=True)

        self.play_btn = tk.Button(
            fi, command=self._on_play_clicked,
            bg=GOLD, fg="#12100a", activebackground=GOLD_LIGHT, activeforeground="#000",
            relief="flat", font=("Segoe UI", 12, "bold"), padx=38, pady=10, cursor="hand2"
        )
        self.play_btn.pack(side="right")

    # ------------------------------------------------------------------
    # i18n & Language Switching
    # ------------------------------------------------------------------
    def _set_ui_lang(self, lang: str):
        self.lang = normalize_lang(lang)
        self.cfg["language"] = self.lang
        save_launcher_config(self.cfg)
        self._apply_translations()
        self._populate_server_table()
        self._update_selected_banner()
        self._refresh_client_status()
        if self.current_page == "account":
            self._render_account_page()
        elif self.current_page == "client":
            self._refresh_mods_view()

    def _set_game_lang(self, glang: str):
        self.game_lang = normalize_lang(glang)
        self.cfg["game_language"] = self.game_lang
        save_launcher_config(self.cfg)
        self._refresh_game_lang_ui()

    def _auto_refresh_label_for(self, sec: int) -> str:
        return self._t("auto_off") if sec <= 0 else self._t("auto_sec", sec=sec)

    def _apply_translations(self):
        self.root.title(self._t("app_title_launcher"))
        self.hdr_sub_lbl.config(text=self._t("subtitle_launcher"))

        for code, btn in (("ru", self.btn_lang_ru), ("en", self.btn_lang_en), ("es", self.btn_lang_es)):
            if self.lang == code:
                btn.config(bg=GOLD, fg="#12100a")
            else:
                btn.config(bg=BG_CARD, fg=TEXT_MUTED)

        self.nav_btns["servers"].config(text=self._t("nav_servers"))
        self.nav_btns["account"].config(text=self._t("nav_account"))
        self.nav_btns["client"].config(text=self._t("nav_client"))

        self.subtab_btns["favorites"].config(text=self._t("subtab_favorites"))
        self.subtab_btns["internet"].config(text=self._t("subtab_internet"))
        self.subtab_btns["lan"].config(text=self._t("subtab_lan"))
        self.subtab_btns["history"].config(text=self._t("subtab_history"))

        self.btn_add_srv.config(text=self._t("btn_add_srv"))
        self.btn_add_fav.config(text=self._t("btn_add_fav"))
        self.btn_del_srv.config(text=self._t("btn_del_srv"))
        self.btn_clear_hist.config(text=self._t("btn_clear_hist"))
        self.btn_refresh_srv.config(text=self._t("btn_refresh"))
        self.auto_refresh_lbl.config(text=self._t("auto_refresh_lbl"))
        vals = [self._auto_refresh_label_for(s) for s in AUTO_REFRESH_CHOICES]
        self.auto_refresh_combo["values"] = vals
        self.auto_refresh_var.set(self._auto_refresh_label_for(self.auto_refresh_sec))
        self.btn_shop.config(text=self._t("btn_shop"))
        self.btn_promo.config(text=self._t("btn_promo"))

        col_titles = [
            ("status", self._t("col_status"), "center"),
            ("access", self._t("col_access"), "center"),
            ("name", self._t("col_name"), "w"),
            ("addr", self._t("col_addr"), "w"),
            ("online", self._t("col_online"), "center"),
            ("ping", self._t("col_ping"), "center"),
            ("vip", self._t("col_vip"), "center"),
            ("mods", self._t("col_mods"), "center"),
        ]
        for cid, txt, anc in col_titles:
            self.tree.heading(cid, text=txt, anchor=anc)

        self.cli_dir_lbl.config(text=self._t("cli_dir_title"))
        self.btn_autofind.config(text=self._t("btn_autofind"))
        self.btn_browse.config(text=self._t("btn_browse"))
        self.btn_patch_1click.config(text=self._t("btn_patch_1click"))
        self.btn_restore_bak.config(text=self._t("btn_restore_bak"))
        self.btn_open_dir.config(text=self._t("btn_open_dir"))

        self.glang_title_lbl.config(text=self._t("glang_title"))
        self.glang_desc_lbl.config(text=self._t("glang_desc"))
        self.btn_glang_ru.config(text=self._t("glang_ru_btn"))
        self.btn_glang_en.config(text=self._t("glang_en_btn"))
        self.btn_glang_es.config(text=self._t("glang_es_btn"))
        self.btn_glang_import.config(text=self._t("glang_import_btn"))
        self.btn_glang_reset.config(text=self._t("glang_reset_btn"))

        self.upd_title_lbl.config(text=self._t("upd_title"))
        self.upd_ver_lbl.config(text=self._t("upd_cur_ver", ver=APP_VERSION))
        self.chk_upd_auto_check.config(text=self._t("upd_chk_auto_check"))
        self.chk_upd_auto_dl.config(text=self._t("upd_chk_auto_dl"))
        self.btn_upd_check.config(text=self._t("upd_btn_check"))
        self.btn_upd_gh.config(text=self._t("upd_btn_open_gh"))
        self._refresh_updater_widgets()

        self.mods_title_lbl.config(text=self._t("mods_title"))
        self.pref_mode_lbl.config(text=self._t("pref_mode_lbl"))
        self.pref_map_lbl.config(text=self._t("pref_map_lbl"))
        self._refresh_match_prefs_widgets()

        self._refresh_game_lang_ui()

        if not self._is_launching:
            self.play_btn.config(text=self._t("btn_play"))
            if self._last_refresh_ts:
                self._set_refreshed_status()
            else:
                self.status_bar.config(text=self._t("status_ready"))

    def _refresh_game_lang_ui(self):
        pill_key = {"ru": "pill_game_lang_ru", "es": "pill_game_lang_es"}.get(self.game_lang, "pill_game_lang_en")
        self.glang_pill.config(
            text=self._t(pill_key),
            fg=GOLD_LIGHT if self.game_lang in ("ru", "es") else TEXT_MAIN,
        )
        for code, btn in (("ru", self.btn_glang_ru), ("en", self.btn_glang_en), ("es", self.btn_glang_es)):
            if self.game_lang == code:
                btn.config(bg="#2b2412", fg=GOLD_LIGHT, highlightbackground=GOLD, highlightthickness=1)
            else:
                btn.config(bg=BG_CARD, fg=TEXT_MUTED, highlightthickness=0)

        loc = inspect_game_localization(self.game_dir_var.get().strip())
        if self.game_lang == "en":
            self.glang_status_lbl.config(text=self._t("glang_st_en"), fg=TEXT_MUTED)
        elif self.game_lang == "es":
            if loc.get("es_source") == "custom":
                self.glang_status_lbl.config(text="✓ " + self._t("glang_st_es_custom", pack=loc["active_es_pack"]), fg=OK_GREEN)
            elif loc.get("es_source") == "builtin":
                self.glang_status_lbl.config(text="✓ " + self._t("glang_st_es_builtin", pack=loc["active_es_pack"]), fg=OK_GREEN)
            else:
                self.glang_status_lbl.config(text="● " + self._t("glang_st_es_missing"), fg=WARN_AMBER)
        elif loc["source"] == "custom":
            self.glang_status_lbl.config(text="✓ " + self._t("glang_st_ru_custom", pack=loc["active_ru_pack"]), fg=OK_GREEN)
        elif loc["source"] == "builtin":
            self.glang_status_lbl.config(text="✓ " + self._t("glang_st_ru_builtin", pack=loc["active_ru_pack"]), fg=OK_GREEN)
        else:
            self.glang_status_lbl.config(text="● " + self._t("glang_st_ru_missing"), fg=WARN_AMBER)

        self.btn_glang_reset.config(state="normal" if loc["has_custom"] else "disabled")

    # ------------------------------------------------------------------
    # GitHub Releases Auto-Updater (Launcher)
    # ------------------------------------------------------------------
    def _save_updater_prefs(self):
        self.cfg["auto_check_updates"] = bool(self.auto_check_updates_var.get())
        self.cfg["auto_download_updates"] = bool(self.auto_download_updates_var.get())
        save_launcher_config(self.cfg)

    def _refresh_updater_widgets(self):
        info = self._update_info
        if not info:
            self.btn_upd_install.config(
                text=self._t("upd_btn_install", tag="—"),
                state="disabled",
            )
            self.upd_status_lbl.config(text=self._t("upd_up_to_date", ver=f"v{APP_VERSION}"), fg=TEXT_MUTED)
            self.update_pill.pack_forget()
            return
        if not info.get("ok"):
            self.btn_upd_install.config(text=self._t("upd_btn_install", tag="—"), state="disabled")
            self.upd_status_lbl.config(text=self._t("upd_err", err=info.get("error", "")), fg=ERR_RED)
            self.update_pill.pack_forget()
            return
        tag = info.get("latest_tag") or f"v{APP_VERSION}"
        if info.get("update_available"):
            self.btn_upd_install.config(
                text=self._t("upd_btn_install", tag=tag),
                state=("disabled" if self._update_busy else "normal"),
            )
            self.upd_status_lbl.config(text="★ " + self._t("upd_avail", tag=tag), fg=OK_GREEN)
            self.update_pill.config(text=self._t("upd_avail_pill", tag=tag))
            if not self.update_pill.winfo_ismapped():
                self.update_pill.pack(side="left", padx=(0, 10), before=self._lang_wrap)
        else:
            self.btn_upd_install.config(text=self._t("upd_btn_install", tag=tag), state="disabled")
            self.upd_status_lbl.config(text="✓ " + self._t("upd_up_to_date", ver=tag), fg=OK_GREEN)
            self.update_pill.pack_forget()

    def _open_github_releases_page(self):
        url = (self._update_info or {}).get("release_url") or f"https://github.com/{DEFAULT_GITHUB_REPO}/releases/latest"
        webbrowser.open(url)

    def _on_update_pill_clicked(self):
        info = self._update_info or {}
        if not info.get("update_available"):
            self._switch_page("client")
            return
        tag = info.get("latest_tag") or ""
        if messagebox.askyesno(
            self._t("upd_confirm_title"),
            self._t("upd_confirm_msg", tag=tag, cur=APP_VERSION),
            parent=self.root,
        ):
            self._install_github_update_now()

    def _check_github_updates_async(self, startup: bool = False):
        if self._update_busy or self._closed:
            return
        self._update_busy = True
        self.btn_upd_check.config(state="disabled")
        self.upd_status_lbl.config(text=self._t("upd_checking"), fg=WARN_AMBER)

        def _worker():
            res = check_github_release(self.cfg.get("github_repo") or DEFAULT_GITHUB_REPO)

            def _done():
                self._update_busy = False
                if self._closed:
                    return
                self.btn_upd_check.config(state="normal")
                self._update_info = res
                self._refresh_updater_widgets()
                if res.get("ok") and res.get("update_available"):
                    if not self._is_launching:
                        self.status_bar.config(text=self._t("upd_avail", tag=res.get("latest_tag")), fg=OK_GREEN)
                    if startup and self.auto_download_updates_var.get() and res.get("exe_url") and getattr(sys, "frozen", False):
                        self._install_github_update_now()

            self.root.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _install_github_update_now(self):
        if self._update_busy or self._closed:
            return
        info = self._update_info or {}
        tag = info.get("latest_tag") or ""
        exe_url = info.get("exe_url") or ""
        if not exe_url:
            messagebox.showinfo(self._t("upd_confirm_title"), self._t("upd_no_asset", tag=tag or "latest"))
            self._open_github_releases_page()
            return

        self._update_busy = True
        self.btn_upd_check.config(state="disabled")
        self.btn_upd_install.config(state="disabled")
        exp_size = int(info.get("exe_size") or 0)

        def _on_prog(written: int, total: int):
            pct = int(written * 100 / total) if total > 0 else 0
            mb = written / (1024 * 1024)
            txt = self._t("upd_downloading", tag=tag, pct=pct, mb=mb)
            if not self._closed:
                self.root.after(0, lambda m=txt: (
                    self.upd_status_lbl.config(text=m, fg=GOLD_LIGHT),
                    self.status_bar.config(text=m, fg=GOLD_LIGHT) if not self._is_launching else None,
                ))

        def _worker():
            try:
                outcome = download_and_install_launcher_update(exe_url, expected_size=exp_size, progress_cb=_on_prog)

                def _ok():
                    self._update_busy = False
                    if self._closed:
                        return
                    if outcome == "restarting":
                        msg = self._t("upd_restarting")
                        self.upd_status_lbl.config(text=msg, fg=OK_GREEN)
                        self.status_bar.config(text=msg, fg=OK_GREEN)
                        self.root.after(250, self._on_close)
                    else:
                        saved_path = outcome.split("saved:", 1)[-1]
                        msg = self._t("upd_saved_src", path=saved_path)
                        self.upd_status_lbl.config(text="✓ " + msg, fg=OK_GREEN)
                        self.btn_upd_check.config(state="normal")
                        messagebox.showinfo(self._t("dlg_done_title"), msg)

                self.root.after(0, _ok)
            except Exception as ex:
                err_s = str(ex)

                def _fail(msg=err_s):
                    self._update_busy = False
                    if self._closed:
                        return
                    self.btn_upd_check.config(state="normal")
                    self._refresh_updater_widgets()
                    self.upd_status_lbl.config(text=self._t("upd_err", err=msg), fg=ERR_RED)
                    messagebox.showerror(self._t("dlg_err_title"), self._t("upd_err", err=msg))

                self.root.after(0, _fail)

        threading.Thread(target=_worker, daemon=True).start()

    def _import_custom_ru_pack(self):
        gdir = self.game_dir_var.get().strip()
        if not is_valid_game_dir(gdir):
            messagebox.showwarning(self._t("dlg_nodir_title"), self._t("dlg_nodir_msg"))
            return
        src = filedialog.askopenfilename(
            title=self._t("glang_import_title"),
            filetypes=[("Total War Pack", "*.pack"), ("All files", "*.*")],
        )
        if not src:
            return
        try:
            pack_name = install_external_ru_pack(gdir, src)
            self._set_game_lang("ru")
            messagebox.showinfo(self._t("glang_import_ok_title"), self._t("glang_import_ok_msg", pack=pack_name))
        except Exception as ex:
            messagebox.showerror(self._t("dlg_err_title"), self._t("glang_import_err", err=str(ex)))

    def _reset_custom_ru_pack(self):
        gdir = self.game_dir_var.get().strip()
        if remove_external_ru_pack(gdir):
            self._refresh_game_lang_ui()
            messagebox.showinfo(self._t("dlg_done_title"), self._t("glang_reset_ok"))

    # ------------------------------------------------------------------
    # Server Password Prompt & Verification Helpers
    # ------------------------------------------------------------------
    def _pw_headers(self, skey: str) -> dict[str, str]:
        pw = self.server_passwords.get(skey, "")
        return {"X-Server-Password": pw} if pw else {}

    def _format_retry_duration(self, seconds: int) -> str:
        sec = max(1, int(seconds))
        if self.lang == "ru":
            if sec >= 3600:
                h, m = sec // 3600, (sec % 3600) // 60
                return f"{h} ч {m} мин" if m else f"{h} ч"
            if sec >= 60:
                m, s = sec // 60, sec % 60
                return f"{m} мин {s} сек" if (s and m < 10) else f"{m} мин"
            return f"{sec} сек"
        if sec >= 3600:
            h, m = sec // 3600, (sec % 3600) // 60
            return f"{h}h {m}m" if m else f"{h}h"
        if sec >= 60:
            m, s = sec // 60, sec % 60
            return f"{m}m {s}s" if (s and m < 10) else f"{m}m"
        return f"{sec}s"

    def _record_server_history(self, srv: dict):
        skey = f"{srv['ip']}:{srv['port']}"
        meta = self.server_meta_cache.get(skey) or {}
        name = str(meta.get("name") or srv.get("name") or skey)
        entry = {
            "name": name,
            "ip": str(srv["ip"]),
            "port": int(srv["port"]),
            "last_connected": int(time.time()),
        }
        self.history_servers = [
            entry,
            *[s for s in self.history_servers if f"{s['ip']}:{s['port']}" != skey],
        ][:100]
        save_server_history(self.history_servers)
        if self.server_subtab == "history":
            self._populate_server_table()

    def _clear_history(self):
        if not self.history_servers:
            return
        if not messagebox.askyesno(self._t("dlg_clear_hist_title"), self._t("dlg_clear_hist_ask")):
            return
        self.history_servers = []
        save_server_history([])
        if self.server_subtab == "history":
            self.selected_key = None
            self._populate_server_table()
            self._update_selected_banner()
            if not self._is_launching:
                self.status_bar.config(text=self._t("history_cleared_status"), fg=TEXT_MUTED)

    def _prompt_and_verify_password(self, srv: dict, force_prompt: bool = False) -> bool:
        """
        Ensures we have a valid saved password for a password-protected server.
        Returns True if server is open or password verified; False if user cancelled or rate-limited.
        """
        skey = f"{srv['ip']}:{srv['port']}"
        meta = self.server_meta_cache.get(skey) or {}
        if not force_prompt and not meta.get("password_protected"):
            return True

        # If we already have a saved password and not forced to re-prompt, verify quickly
        if not force_prompt and self.server_passwords.get(skey):
            code, data = http_json(
                f"http://{skey}/api/server/verify_password",
                method="POST",
                payload={"server_password": self.server_passwords[skey]},
                headers={"X-Server-Password": self.server_passwords[skey]},
                timeout=3.0,
            )
            if code == 200:
                return True
            if code == 429:
                dur = self._format_retry_duration(int(data.get("retry_after", 300)))
                messagebox.showerror(self._t("srv_pw_title"), self._t("rate_limited_msg", dur=dur))
                return False
            # Stale/changed password -> clear and prompt user!
            self.server_passwords.pop(skey, None)
            save_server_passwords(self.server_passwords)

        while True:
            entered = simpledialog.askstring(
                self._t("srv_pw_title"),
                self._t("srv_pw_prompt", name=srv.get("name", skey), skey=skey),
                show="•",
                parent=self.root,
            )
            if entered is None:
                return False
            code, data = http_json(
                f"http://{skey}/api/server/verify_password",
                method="POST",
                payload={"server_password": entered},
                headers={"X-Server-Password": entered},
                timeout=3.5,
            )
            if code == 200:
                self.server_passwords[skey] = entered
                save_server_passwords(self.server_passwords)
                self._record_server_history(srv)
                return True
            if code == 429:
                dur = self._format_retry_duration(int(data.get("retry_after", 300)))
                messagebox.showerror(self._t("srv_pw_title"), self._t("rate_limited_msg", dur=dur))
                return False
            msg = self._t("srv_pw_wrong")
            if isinstance(data, dict) and data.get("attempts_remaining") is not None:
                msg += self._t("attempts_left_suffix", n=data["attempts_remaining"])
            messagebox.showerror(self._t("srv_pw_title"), msg)

    # ------------------------------------------------------------------
    # Server Browser, DHT/LAN Beacon & Periodic Auto-Refresh Logic
    # ------------------------------------------------------------------
    def _on_auto_refresh_changed(self, _ev=None):
        idx = self.auto_refresh_combo.current()
        if 0 <= idx < len(AUTO_REFRESH_CHOICES):
            self.auto_refresh_sec = AUTO_REFRESH_CHOICES[idx]
            self.cfg["auto_refresh_sec"] = self.auto_refresh_sec
            save_launcher_config(self.cfg)
            self._schedule_auto_refresh()
            if self._last_refresh_ts and not self._is_launching:
                self._set_refreshed_status()

    def _schedule_auto_refresh(self):
        if self._auto_timer_id:
            try:
                self.root.after_cancel(self._auto_timer_id)
            except Exception:
                pass
            self._auto_timer_id = None
        if self._closed or self.auto_refresh_sec <= 0:
            return
        self._auto_timer_id = self.root.after(self.auto_refresh_sec * 1000, self._on_auto_refresh_tick)

    def _on_auto_refresh_tick(self):
        self._auto_timer_id = None
        if self._closed:
            return
        if not self._is_launching and self._refresh_in_flight <= 0 and not self._beacon_scanning:
            self._refresh_active_list(manual=False)
        self._schedule_auto_refresh()

    def _refresh_active_list(self, manual: bool = False):
        if self.server_subtab == "internet":
            # On periodic auto-refresh, re-query DHT at most once per 60s; otherwise re-ping found servers
            if manual or (time.monotonic() - self._last_dht_scan_at >= 60.0) or not self.internet_servers:
                self._scan_internet_beacon(force=manual)
            else:
                self._ping_server_list(self.internet_servers, manual=False)
        elif self.server_subtab == "lan":
            self._scan_lan_beacon()
        elif self.server_subtab == "history":
            if self.history_servers:
                self._ping_server_list(self.history_servers, manual=manual)
            elif manual and not self._is_launching:
                self.status_bar.config(text=self._t("history_empty_status"), fg=TEXT_MUTED)
        else:
            self._refresh_favorites_servers(manual=manual)

    def _scan_internet_beacon(self, force: bool = False):
        if self._closed or self._beacon_scanning:
            return
        self._beacon_scanning = True
        self._last_dht_scan_at = time.monotonic()
        if not self._is_launching:
            self.status_bar.config(text=self._t("beacon_scanning_inet"), fg=WARN_AMBER)

        def _worker():
            candidates = discover_internet_candidates(marker=self.beacon_marker, timeout=6.0, include_registry=True)
            verified: list[dict] = []
            lock = threading.Lock()

            def _probe(ip: str, port: int):
                skey = f"{ip}:{port}"
                t0 = time.perf_counter()
                code, data = http_json(f"http://{skey}/api/server/info", timeout=2.5)
                ms = int((time.perf_counter() - t0) * 1000)
                if code == 200 and isinstance(data, dict) and data.get("status") == "ok" and data.get("version"):
                    data["_online"] = True
                    data["_ping_ms"] = ms
                    with lock:
                        self.server_meta_cache[skey] = data
                        verified.append({"name": data.get("name") or f"Server ({ip})", "ip": ip, "port": port})

            threads = [threading.Thread(target=_probe, args=(ip, port), daemon=True) for ip, port in candidates[:48]]
            for th in threads:
                th.start()
            for th in threads:
                th.join(timeout=3.0)

            verified.sort(key=lambda s: (-(self.server_meta_cache.get(f"{s['ip']}:{s['port']}", {}).get("online_players", 0)), s["name"]))

            def _done():
                self._beacon_scanning = False
                if self._closed:
                    return
                self.internet_servers = verified
                self._last_refresh_ts = time.strftime("%H:%M:%S")
                if self.server_subtab == "internet":
                    self._populate_server_table()
                    if verified and (not self.selected_key or not self.tree.exists(self.selected_key)):
                        self.selected_key = f"{verified[0]['ip']}:{verified[0]['port']}"
                        self.tree.selection_set(self.selected_key)
                    self._update_selected_banner()
                    if not self._is_launching:
                        if verified:
                            self.status_bar.config(text=self._t("beacon_found_inet", cnt=len(verified)), fg=OK_GREEN)
                        else:
                            self.status_bar.config(text=self._t("beacon_empty_inet"), fg=TEXT_MUTED)

            self.root.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _scan_lan_beacon(self):
        if self._closed or self._beacon_scanning:
            return
        self._beacon_scanning = True
        if not self._is_launching:
            self.status_bar.config(text=self._t("beacon_scanning_lan"), fg=WARN_AMBER)

        def _worker():
            found = discover_lan_servers(marker=self.beacon_marker, timeout=1.0)
            verified: list[dict] = []
            for item in found:
                skey = f"{item['ip']}:{item['port']}"
                t0 = time.perf_counter()
                code, data = http_json(f"http://{skey}/api/server/info", timeout=2.0)
                ms = int((time.perf_counter() - t0) * 1000)
                if code == 200 and isinstance(data, dict) and data.get("status") == "ok":
                    data["_online"] = True
                    data["_ping_ms"] = ms
                    self.server_meta_cache[skey] = data
                    verified.append({"name": data.get("name") or item["name"], "ip": item["ip"], "port": item["port"]})
                else:
                    self.server_meta_cache[skey] = {**item, "_online": True, "_ping_ms": ms}
                    verified.append({"name": item["name"], "ip": item["ip"], "port": item["port"]})

            def _done():
                self._beacon_scanning = False
                if self._closed:
                    return
                self.lan_servers = verified
                self._last_refresh_ts = time.strftime("%H:%M:%S")
                if self.server_subtab == "lan":
                    self._populate_server_table()
                    if verified and (not self.selected_key or not self.tree.exists(self.selected_key)):
                        self.selected_key = f"{verified[0]['ip']}:{verified[0]['port']}"
                        self.tree.selection_set(self.selected_key)
                    self._update_selected_banner()
                    if not self._is_launching:
                        if verified:
                            self.status_bar.config(text=self._t("beacon_found_lan", cnt=len(verified)), fg=OK_GREEN)
                        else:
                            self.status_bar.config(text=self._t("beacon_empty_lan"), fg=TEXT_MUTED)

            self.root.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _set_refreshed_status(self):
        if self._is_launching:
            return
        if self.auto_refresh_sec > 0:
            self.status_bar.config(
                text=self._t("status_refreshed_auto", ts=self._last_refresh_ts, sec=self.auto_refresh_sec),
                fg=TEXT_MUTED,
            )
        else:
            self.status_bar.config(
                text=self._t("status_refreshed", ts=self._last_refresh_ts),
                fg=TEXT_MUTED,
            )

    def _get_selected_server(self) -> dict | None:
        if not self.selected_key:
            return None
        for lst in (self._active_server_list(), self.servers, self.internet_servers, self.lan_servers, self.history_servers):
            for s in lst:
                if f"{s['ip']}:{s['port']}" == self.selected_key:
                    return s
        return None

    def _populate_server_table(self):
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for s in self._active_server_list():
            skey = f"{s['ip']}:{s['port']}"
            meta = self.server_meta_cache.get(skey)
            if meta and meta.get("_online"):
                st_txt = self._t("st_online")
                acc_txt = self._t("access_locked") if meta.get("password_protected") else self._t("access_open")
                name = meta.get("name") or s["name"]
                online = f"{meta.get('online_players', 0)}/{meta.get('max_players', 200)}"
                ping = self._t("ping_ms", ms=meta.get("_ping_ms", 0))
                vip = f"x{meta.get('vip_multiplier', 1.5)}"
                mods = str(meta.get("mods_count", 0))
            elif meta is not None:
                st_txt, acc_txt, name, online, ping, vip, mods = self._t("st_offline"), "—", s["name"], "—", "—", "—", "—"
            else:
                st_txt, acc_txt, name, online, ping, vip, mods = self._t("st_probing"), "—", s["name"], "—", "—", "—", "—"
            self.tree.insert("", "end", iid=skey, values=(st_txt, acc_txt, name, skey, online, ping, vip, mods))

        if self.selected_key and self.tree.exists(self.selected_key):
            self.tree.selection_set(self.selected_key)

    def _select_initial_server(self):
        last = self.cfg.get("last_server")
        if last and self.tree.exists(last):
            self.selected_key = last
        elif self.servers:
            self.selected_key = f"{self.servers[0]['ip']}:{self.servers[0]['port']}"
        if self.selected_key and self.tree.exists(self.selected_key):
            self.tree.selection_set(self.selected_key)
            self._update_selected_banner()

    def _on_server_selected(self, _ev=None):
        sel = self.tree.selection()
        if not sel:
            return
        self.selected_key = sel[0]
        if self.server_subtab == "favorites":
            self.cfg["last_server"] = self.selected_key
            save_launcher_config(self.cfg)
        self._update_selected_banner()

    def _update_selected_banner(self):
        srv = self._get_selected_server()
        if not srv:
            self.srv_title_lbl.config(text=self._t("select_srv_hint"))
            self.srv_motd_lbl.config(text=self._t("select_srv_sub"))
            return
        skey = f"{srv['ip']}:{srv['port']}"
        meta = self.server_meta_cache.get(skey) or {}
        if meta.get("_online"):
            lock_txt = self._t("banner_locked") if meta.get("password_protected") else self._t("banner_open")
            self.srv_title_lbl.config(
                text=self._t(
                    "srv_banner_online",
                    name=meta.get("name", srv["name"]),
                    skey=skey,
                    online=meta.get("online_players", 0),
                    battles=meta.get("active_battles", 0),
                ) + f"   •   {lock_txt}"
            )
            self.srv_motd_lbl.config(text=meta.get("motd", ""))
        else:
            self.srv_title_lbl.config(text=f"{srv['name']}   •   {skey}")
            self.srv_motd_lbl.config(text=self._t("srv_offline_msg"))

        sess = self.sessions.get(skey)
        if sess and sess.get("token"):
            vip = sess.get("vip") or {}
            unit = "ч" if self.lang == "ru" else "h"
            v_str = f" • VIP {vip.get('remaining_hours', 0)}{unit}" if vip.get("active") else ""
            self.acc_pill.config(text=f"{sess.get('username')}{v_str}", fg=GOLD_LIGHT)
        else:
            self.acc_pill.config(text=self._t("pill_login"), fg=TEXT_MAIN)
        self._refresh_match_prefs_widgets()

    def _current_mode_list(self) -> list[str]:
        out: list[str] = []
        if self.pref_terr_var.get():
            out.append("territory")
        if self.pref_clas_var.get():
            out.append("annihilation")
        return out or ["territory", "annihilation"]

    def _active_server_maps_meta(self) -> list[dict]:
        srv = self._get_selected_server()
        meta = self.server_meta_cache.get(f"{srv['ip']}:{srv['port']}") if srv else None
        srv_maps = (meta or {}).get("maps")
        return srv_maps if (isinstance(srv_maps, list) and srv_maps) else DEFAULT_BATTLE_MAPS

    def _map_disp_name(self, m_info: dict | None, fallback: str = "") -> str:
        if not m_info:
            return fallback
        if self.lang == "ru":
            return str(m_info.get("name_ru") or m_info.get("name_en") or fallback)
        if self.lang == "es":
            if m_info.get("name_es"):
                return str(m_info["name_es"])
            # Fallback to local DEFAULT_BATTLE_MAPS ES translation when server is older (< v1.7)
            for dm in DEFAULT_BATTLE_MAPS:
                if dm["key"] == m_info.get("key") and dm.get("name_es"):
                    return str(dm["name_es"])
        return str(m_info.get("name_en") or fallback)

    def _refresh_match_prefs_widgets(self):
        self.chk_pref_terr.config(text=self._t("pref_chk_territory"))
        self.chk_pref_clas.config(text=self._t("pref_chk_classic"))
        maps_src = self._active_server_maps_meta()
        avail_keys = [str(m.get("key") or "") for m in maps_src if m.get("key")]
        sel = [k for k in self.pref_maps_selected if k in avail_keys]
        if not sel:
            sel = list(avail_keys)
            self.pref_maps_selected = list(avail_keys)

        if len(sel) >= len(avail_keys):
            btn_txt = self._t("pref_map_random", cnt=len(avail_keys))
        elif len(sel) == 1:
            m_info = next((m for m in maps_src if m.get("key") == sel[0]), None)
            disp = self._map_disp_name(m_info, sel[0])
            btn_txt = f"{disp} ▾"
        else:
            btn_txt = self._t("pref_map_count", sel=len(sel), tot=len(avail_keys))
        self.btn_pref_maps.config(text=btn_txt)

    def _on_mode_chk_toggled(self, changed: str):
        if not self.pref_terr_var.get() and not self.pref_clas_var.get():
            # Keep at least one mode checked
            if changed == "territory":
                self.pref_terr_var.set(True)
            else:
                self.pref_clas_var.set(True)
            return
        self._persist_and_push_match_prefs()

    def _open_map_filter_dialog(self):
        maps_src = self._active_server_maps_meta()
        dlg = tk.Toplevel(self.root)
        dlg.title(self._t("pref_map_dlg_title"))
        dlg.configure(bg=BG_PANEL)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)
        apply_dark_titlebar(dlg)

        wrap = tk.Frame(dlg, bg=BG_PANEL)
        wrap.pack(fill="both", expand=True, padx=18, pady=14)
        tk.Label(wrap, text=self._t("pref_map_dlg_title"), font=("Segoe UI", 12, "bold"), bg=BG_PANEL, fg=GOLD_LIGHT).pack(anchor="w")
        tk.Label(wrap, text=self._t("pref_map_dlg_sub"), font=("Segoe UI", 9), bg=BG_PANEL, fg=TEXT_MUTED, wraplength=460, justify="left").pack(anchor="w", pady=(2, 10))

        cur_set = set(self.pref_maps_selected)
        vars_by_key: dict[str, tk.BooleanVar] = {}
        grid = tk.Frame(wrap, bg=BG_DARK, highlightbackground=BORDER, highlightthickness=1)
        grid.pack(fill="x", pady=(0, 10))

        for idx, m in enumerate(maps_src):
            mk = str(m.get("key") or "")
            if not mk:
                continue
            disp = self._map_disp_name(m, mk)
            if m.get("hidden_unlock"):
                disp = f"★ {disp}"
            v = tk.BooleanVar(value=(mk in cur_set))
            vars_by_key[mk] = v
            cb = tk.Checkbutton(
                grid, text=disp, variable=v,
                bg=BG_DARK, fg=(GOLD_LIGHT if m.get("hidden_unlock") else TEXT_MAIN),
                selectcolor=BG_INPUT, activebackground=BG_DARK, activeforeground="#fff",
                font=("Segoe UI", 10, "bold" if m.get("hidden_unlock") else "normal"),
                anchor="w", cursor="hand2", padx=10, pady=4, bd=0, highlightthickness=0
            )
            cb.grid(row=idx // 2, column=idx % 2, sticky="w", padx=6, pady=2)

        def _sel_all():
            for v in vars_by_key.values():
                v.set(True)

        def _sel_hidden():
            hidden_keys = {m["key"] for m in maps_src if m.get("hidden_unlock")}
            for k, v in vars_by_key.items():
                v.set(k in hidden_keys)

        def _apply():
            chosen = [k for k, v in vars_by_key.items() if v.get()]
            if not chosen:
                messagebox.showwarning(self._t("pref_map_dlg_title"), self._t("pref_need_one_map"), parent=dlg)
                return
            self.pref_maps_selected = chosen
            dlg.destroy()
            self._persist_and_push_match_prefs()

        btn_row = tk.Frame(wrap, bg=BG_PANEL)
        btn_row.pack(fill="x", pady=(4, 0))
        tk.Button(
            btn_row, text=self._t("pref_btn_all", cnt=len(maps_src)), command=_sel_all,
            bg=BG_CARD, fg=TEXT_MAIN, activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=6, cursor="hand2"
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            btn_row, text=self._t("pref_btn_hidden"), command=_sel_hidden,
            bg="#262011", fg=GOLD_LIGHT, activebackground="#3b3118", activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=6, cursor="hand2"
        ).pack(side="left")

        tk.Button(
            btn_row, text=self._t("pref_btn_save"), command=_apply,
            bg=GOLD, fg="#12100a", activebackground=GOLD_LIGHT, activeforeground="#000",
            relief="flat", font=("Segoe UI", 9, "bold"), padx=18, pady=6, cursor="hand2"
        ).pack(side="right")
        tk.Button(
            btn_row, text=self._t("pref_btn_cancel"), command=dlg.destroy,
            bg=BG_CARD, fg=TEXT_MUTED, activebackground=BG_HOVER, activeforeground="#fff",
            relief="flat", font=("Segoe UI", 9), padx=12, pady=6, cursor="hand2"
        ).pack(side="right", padx=(0, 6))

    def _persist_and_push_match_prefs(self):
        modes_payload = self._current_mode_list()
        maps_payload = list(self.pref_maps_selected)
        self.cfg["preferred_modes"] = modes_payload
        self.cfg["preferred_maps"] = maps_payload
        save_launcher_config(self.cfg)
        self._refresh_match_prefs_widgets()

        mode_str = " + ".join(
            self._t("pref_chk_territory") if m == "territory" else self._t("pref_chk_classic")
            for m in modes_payload
        )
        if not self._is_launching:
            self.status_bar.config(
                text=self._t("pref_saved_status", mode=mode_str, map=self.btn_pref_maps.cget("text").rstrip(" ▾")),
                fg=GOLD_LIGHT,
            )

        # Live-push to currently selected online server if authenticated
        srv = self._get_selected_server()
        if not srv:
            return
        skey = f"{srv['ip']}:{srv['port']}"
        sess = self.sessions.get(skey)
        if not sess or not sess.get("token"):
            return
        pw_hdrs = self._pw_headers(skey)

        def _push():
            http_json(
                f"http://{skey}/api/player/match_prefs",
                method="POST",
                payload={"token": sess["token"], "modes": modes_payload, "maps": maps_payload},
                headers={"X-Session-Token": sess["token"], **pw_hdrs},
                timeout=3.0,
            )

        threading.Thread(target=_push, daemon=True).start()

    def _refresh_favorites_servers(self, manual: bool = False):
        self._ping_server_list(self.servers, manual=manual)

    def _ping_server_list(self, server_list: list[dict], manual: bool = False):
        if self._closed:
            return
        if manual and not self._is_launching:
            self.status_bar.config(text=self._t("status_refreshing"), fg=TEXT_MUTED)

        targets = list(server_list)
        self._refresh_in_flight = len(targets)
        if not targets:
            return

        def _ping_one(s: dict):
            skey = f"{s['ip']}:{s['port']}"
            t0 = time.perf_counter()
            code, data = http_json(f"http://{skey}/api/server/info", timeout=2.5)
            ms = int((time.perf_counter() - t0) * 1000)
            if code == 200 and isinstance(data, dict) and data.get("status") == "ok":
                data["_online"] = True
                data["_ping_ms"] = ms
                self.server_meta_cache[skey] = data
            else:
                self.server_meta_cache[skey] = {"_online": False}
            if not self._closed:
                self.root.after(0, lambda k=skey, ok=(code == 200): self._after_ping_update(k, ok))

        for s in targets:
            threading.Thread(target=_ping_one, args=(s,), daemon=True).start()

    def _after_ping_update(self, skey: str, was_online: bool):
        if self._closed:
            return
        self._refresh_in_flight = max(0, self._refresh_in_flight - 1)
        self._populate_server_table()
        self._update_selected_banner()
        if self.current_page == "client":
            self._refresh_mods_view()
        if self._refresh_in_flight == 0:
            self._last_refresh_ts = time.strftime("%H:%M:%S")
            self._set_refreshed_status()
        if was_online and skey == self.selected_key and skey in self.sessions and self.sessions[skey].get("token"):
            self._refresh_account_balance(silent=True)

    def _add_selected_to_favorites(self):
        srv = self._get_selected_server()
        if not srv:
            messagebox.showwarning(self._t("dlg_nosrv_title"), self._t("dlg_nosrv_msg"))
            return
        skey = f"{srv['ip']}:{srv['port']}"
        if any(f"{s['ip']}:{s['port']}" == skey for s in self.servers):
            messagebox.showinfo(self._t("dlg_exists_title"), self._t("dlg_exists_msg", skey=skey))
            return
        meta = self.server_meta_cache.get(skey) or {}
        name = meta.get("name") or srv["name"]
        self.servers.append({"name": name, "ip": srv["ip"], "port": int(srv["port"])})
        save_servers(self.servers)
        messagebox.showinfo(self._t("fav_added_title"), self._t("fav_added_msg", name=name, skey=skey))

    def _add_server_dialog(self):
        raw = simpledialog.askstring(self._t("dlg_add_title"), self._t("dlg_add_prompt"), parent=self.root)
        if not raw:
            return
        raw = raw.strip().replace("http://", "").replace("https://", "").rstrip("/")
        if ":" in raw:
            ip, p_str = raw.rsplit(":", 1)
            port = int(p_str) if p_str.isdigit() else 8000
        else:
            ip, port = raw, 8000
        skey = f"{ip}:{port}"
        if any(f"{s['ip']}:{s['port']}" == skey for s in self.servers):
            messagebox.showinfo(self._t("dlg_exists_title"), self._t("dlg_exists_msg", skey=skey))
            return
        self.servers.append({"name": self._t("srv_generic", ip=ip), "ip": ip, "port": port})
        save_servers(self.servers)
        self.selected_key = skey
        self.server_subtab = "favorites"
        self._style_server_subtabs()
        self._populate_server_table()
        self._refresh_favorites_servers(manual=True)

    def _delete_selected_server(self):
        srv = self._get_selected_server()
        if not srv:
            return
        if len(self.servers) <= 1:
            messagebox.showwarning(self._t("dlg_del_title"), self._t("dlg_del_min"))
            return
        skey = f"{srv['ip']}:{srv['port']}"
        self.servers = [s for s in self.servers if f"{s['ip']}:{s['port']}" != skey]
        save_servers(self.servers)
        self.selected_key = f"{self.servers[0]['ip']}:{self.servers[0]['port']}"
        self._populate_server_table()
        self._update_selected_banner()

    # ------------------------------------------------------------------
    # Store, Promo Code & Auth Logic (with Server Password Support)
    # ------------------------------------------------------------------
    def _open_server_shop(self):
        srv = self._get_selected_server()
        if not srv:
            return
        skey = f"{srv['ip']}:{srv['port']}"
        meta = self.server_meta_cache.get(skey) or {}
        ext = str(meta.get("external_checkout_url") or "").strip()
        url = ext if ext else f"http://{skey}/shop?lang={self.lang}"
        webbrowser.open(url)

    def _open_promo_dialog(self):
        srv = self._get_selected_server()
        if not srv:
            return
        skey = f"{srv['ip']}:{srv['port']}"
        sess = self.sessions.get(skey)
        if not sess or not sess.get("token"):
            messagebox.showinfo(self._t("dlg_login_req_title"), self._t("dlg_login_req_msg"))
            self._switch_page("account")
            return
        code = simpledialog.askstring(self._t("dlg_promo_title"), self._t("dlg_promo_prompt", name=srv["name"]), parent=self.root)
        if not code or not code.strip():
            return

        def _work():
            status, data = http_json(
                f"http://{skey}/api/promo/redeem",
                method="POST",
                payload={"code": code.strip()},
                headers={"X-Session-Token": sess["token"]},
            )

            def _done():
                if status == 200 and data.get("status") == "ok":
                    g = data.get("granted", {})
                    if data.get("balances"):
                        sess["balances"] = data["balances"]
                        sess["vip"] = {"active": data["balances"].get("vip_active"), "remaining_hours": data["balances"].get("vip_remaining_hours")}
                        save_sessions(self.sessions)
                        self._update_selected_banner()
                        if self.current_page == "account":
                            self._render_account_page()
                    messagebox.showinfo(
                        self._t("dlg_promo_ok_title"),
                        self._t(
                            "dlg_promo_ok_msg",
                            code=data.get("code"),
                            gold=g.get("gold", 0),
                            silver=g.get("silver", 0),
                            fxp=g.get("free_xp", 0),
                            vip=g.get("vip_days", 0),
                        ),
                    )
                else:
                    messagebox.showerror(self._t("dlg_promo_err_title"), data.get("message", self._t("dlg_promo_err_default")))

            self.root.after(0, _done)

        threading.Thread(target=_work, daemon=True).start()

    def _do_auth(self, mode: str):
        srv = self._get_selected_server()
        if not srv:
            return
        skey = f"{srv['ip']}:{srv['port']}"
        u = self.u_entry.get().strip()
        p = self.p_entry.get()
        if len(u) < 3 or len(p) < 3:
            self.auth_msg.config(text=self._t("auth_short_err"), fg=ERR_RED)
            return

        # Enforce server password BEFORE auth if server is locked!
        if not self._prompt_and_verify_password(srv, force_prompt=False):
            return

        self.auth_msg.config(text=self._t("auth_connecting"), fg=WARN_AMBER)
        pw_hdrs = self._pw_headers(skey)

        def _work():
            status, data = http_json(
                f"http://{skey}/api/auth/{mode}",
                method="POST",
                payload={"username": u, "password": p},
                headers=pw_hdrs,
            )

            def _done():
                if status == 200 and data.get("status") == "ok":
                    self.sessions[skey] = {
                        "user_id": data.get("user_id"),
                        "username": data.get("username"),
                        "token": data.get("session_token") or data.get("auth_token"),
                        "vip": data.get("vip") or {},
                        "balances": data.get("balances") or {},
                        "onboarding_seen": bool(data.get("onboarding_seen", False)),
                    }
                    save_sessions(self.sessions)
                    self._record_server_history(srv)
                    self._update_selected_banner()
                    self._render_account_page()
                elif status == 429:
                    dur = self._format_retry_duration(int(data.get("retry_after", 300)))
                    self.auth_msg.config(text=self._t("rate_limited_msg", dur=dur), fg=ERR_RED)
                elif status == 403 and data.get("error") == "server_password_required":
                    self.server_passwords.pop(skey, None)
                    save_server_passwords(self.server_passwords)
                    if self._prompt_and_verify_password(srv, force_prompt=True):
                        self._do_auth(mode)
                    else:
                        self.auth_msg.config(text=self._t("srv_pw_wrong"), fg=ERR_RED)
                else:
                    msg = data.get("message") or self._t("auth_failed")
                    if isinstance(data, dict) and data.get("attempts_remaining") is not None:
                        msg += self._t("attempts_left_suffix", n=data["attempts_remaining"])
                    self.auth_msg.config(text=msg, fg=ERR_RED)

            self.root.after(0, _done)

        threading.Thread(target=_work, daemon=True).start()

    def _refresh_account_balance(self, silent: bool = False):
        srv = self._get_selected_server()
        if not srv:
            return
        skey = f"{srv['ip']}:{srv['port']}"
        sess = self.sessions.get(skey)
        if not sess or not sess.get("token"):
            return

        def _work():
            status, data = http_json(f"http://{skey}/api/account/me", headers={"X-Session-Token": sess["token"]}, timeout=3.0)
            if self._closed:
                return
            if status == 200 and data.get("status") == "ok":
                sess["balances"] = data.get("balances") or {}
                sess["vip"] = data.get("vip") or {}
                sess["onboarding_seen"] = bool(data.get("onboarding_seen", False))
                save_sessions(self.sessions)

                def _upd():
                    self._update_selected_banner()
                    if self.current_page == "account":
                        self._render_account_page()

                self.root.after(0, _upd)
            elif status == 401:
                def _expired():
                    self.sessions.pop(skey, None)
                    save_sessions(self.sessions)
                    self._update_selected_banner()
                    if self.current_page == "account":
                        self._render_account_page()
                    if not silent:
                        self.status_bar.config(text=self._t("session_expired_bar", skey=skey), fg=WARN_AMBER)

                self.root.after(0, _expired)

        threading.Thread(target=_work, daemon=True).start()

    def _logout_selected(self):
        srv = self._get_selected_server()
        if not srv:
            return
        skey = f"{srv['ip']}:{srv['port']}"
        self.sessions.pop(skey, None)
        save_sessions(self.sessions)
        self._update_selected_banner()
        self._render_account_page()

    # ------------------------------------------------------------------
    # Client Finder, Auto-Patcher & Mods View
    # ------------------------------------------------------------------
    def _browse_game_dir(self):
        chosen = filedialog.askdirectory(title=self._t("dlg_browse_title"))
        if chosen:
            self.game_dir_var.set(os.path.normpath(chosen))
            self.cfg["game_dir"] = os.path.normpath(chosen)
            save_launcher_config(self.cfg)
            self._refresh_client_status()

    def _auto_find_game_async(self, silent: bool = False):
        self.patch_pill.config(text=self._t("pill_searching"), fg=WARN_AMBER)

        def _work():
            found = find_game_installations()

            def _done():
                if self._closed:
                    return
                if found:
                    self.game_dir_var.set(found[0])
                    self.cfg["game_dir"] = found[0]
                    save_launcher_config(self.cfg)
                    if not silent:
                        messagebox.showinfo(self._t("dlg_found_title"), self._t("dlg_found_msg", path=found[0]))
                elif not silent:
                    messagebox.showwarning(self._t("dlg_not_found_title"), self._t("dlg_not_found_msg"))
                self._refresh_client_status()

            self.root.after(0, _done)

        threading.Thread(target=_work, daemon=True).start()

    def _refresh_client_status(self):
        gdir = self.game_dir_var.get().strip()
        st = inspect_client_patch_status(gdir)
        if not st["valid"]:
            self.patch_pill.config(text=self._t("pill_not_found"), fg=ERR_RED)
        elif st["ready"]:
            self.patch_pill.config(text=self._t("pill_ready"), fg=OK_GREEN)
        else:
            self.patch_pill.config(text=self._t("pill_need_patch"), fg=WARN_AMBER)

        for w in self.client_checks_frame.winfo_children():
            w.destroy()

        dll_text_map = {
            "patched": self._t("chk_dll_patched"),
            "vanilla": self._t("chk_dll_vanilla"),
            "foreign_migratable": self._t("chk_dll_foreign"),
            "custom": self._t("chk_dll_custom"),
        }
        foreign_tails = st.get("foreign_tails") or []
        items = [
            ("Arena.exe + data/", st["valid"], self._t("chk_exe_ok") if st["valid"] else self._t("chk_exe_no")),
            (
                self._t("chk_dll_label"),
                st["game_dll"] == "patched",
                dll_text_map.get(st["game_dll"], st["game_dll"]),
            ),
            (
                self._t("chk_comp_label"),
                all(v == "installed" for v in st["companions"].values()),
                self._t("chk_comp_val", ok=sum(1 for v in st["companions"].values() if v == "installed"), tot=len(COMPANION_FILES)),
            ),
            ("stack_config.json", st["stack_config"], self._t("chk_stack_ok") if st["stack_config"] else self._t("chk_stack_no")),
        ]
        if foreign_tails:
            items.append((
                self._t("chk_tails_label"),
                False,
                self._t("chk_tails_found", cnt=len(foreign_tails)),
            ))
        for label, ok, detail in items:
            row = tk.Frame(self.client_checks_frame, bg=BG_PANEL)
            row.pack(fill="x", pady=1)
            tk.Label(row, text=("✓" if ok else "●"), width=3, bg=BG_PANEL, fg=(OK_GREEN if ok else WARN_AMBER), font=("Segoe UI", 10, "bold")).pack(side="left")
            tk.Label(row, text=f"{label}: ", bg=BG_PANEL, fg=TEXT_MAIN, font=("Segoe UI", 10, "bold")).pack(side="left")
            tk.Label(row, text=detail, bg=BG_PANEL, fg=(OK_GREEN if ok else TEXT_MUTED), font=("Segoe UI", 10)).pack(side="left")

        self._refresh_game_lang_ui()

    def _patch_client_now(self):
        gdir = self.game_dir_var.get().strip()
        if not is_valid_game_dir(gdir):
            messagebox.showerror(self._t("dlg_nodir_title"), self._t("dlg_nodir_msg"))
            return
        srv = self._get_selected_server() or {"ip": "127.0.0.1", "port": 8000}
        try:
            apply_client_patch(gdir, srv["ip"], int(srv["port"]))
            self.cfg["game_dir"] = os.path.abspath(gdir)
            save_launcher_config(self.cfg)
            self._refresh_client_status()
            messagebox.showinfo(self._t("dlg_patched_title"), self._t("dlg_patched_msg"))
        except Exception as ex:
            messagebox.showerror(self._t("dlg_patch_err_title"), str(ex))

    def _restore_client_now(self):
        gdir = self.game_dir_var.get().strip()
        if not is_valid_game_dir(gdir):
            return
        if not messagebox.askyesno(self._t("dlg_restore_title"), self._t("dlg_restore_ask")):
            return
        try:
            restore_vanilla_backup(gdir)
            self._refresh_client_status()
            messagebox.showinfo(self._t("dlg_done_title"), self._t("dlg_restore_ok"))
        except Exception as ex:
            messagebox.showerror(self._t("dlg_err_title"), str(ex))

    def _open_game_folder(self):
        gdir = self.game_dir_var.get().strip()
        if os.path.isdir(gdir) and sys.platform == "win32":
            os.startfile(gdir)

    def _refresh_mods_view(self):
        srv = self._get_selected_server()
        self.mods_text.config(state="normal")
        self.mods_text.delete("1.0", "end")
        if not srv:
            self.mods_text.insert("end", self._t("mods_select_srv"))
        else:
            skey = f"{srv['ip']}:{srv['port']}"
            meta = self.server_meta_cache.get(skey) or {}
            mods = meta.get("mods") or []
            if not meta.get("_online"):
                self.mods_text.insert("end", self._t("mods_offline", skey=skey))
            elif not mods:
                self.mods_text.insert("end", self._t("mods_none", skey=skey))
            else:
                self.mods_text.insert("end", self._t("mods_active", skey=skey, cnt=len(mods)))
                kb_u = self._t("kb_unit")
                for m in mods:
                    kb = max(1, int(m.get("size", 0)) // 1024)
                    self.mods_text.insert("end", f"  • {m['filename']}  (v{m.get('version', '1.0')}, {kb} {kb_u})\n")
        self.mods_text.config(state="disabled")

    # ------------------------------------------------------------------
    # Launch Game (`▶ ИГРАТЬ` / `▶ PLAY`)
    # ------------------------------------------------------------------
    def _on_play_clicked(self):
        srv = self._get_selected_server()
        if not srv:
            messagebox.showwarning(self._t("dlg_nosrv_title"), self._t("dlg_nosrv_msg"))
            return
        gdir = self.game_dir_var.get().strip()
        if not is_valid_game_dir(gdir):
            messagebox.showwarning(self._t("dlg_nogame_title"), self._t("dlg_nogame_msg"))
            self._switch_page("client")
            return

        # 1. Verify client patch status
        st = inspect_client_patch_status(gdir)
        if not st["ready"]:
            if messagebox.askyesno(self._t("dlg_need_patch_title"), self._t("dlg_need_patch_msg")):
                try:
                    apply_client_patch(gdir, srv["ip"], int(srv["port"]))
                    self._refresh_client_status()
                except Exception as ex:
                    messagebox.showerror(self._t("dlg_patch_err_title"), str(ex))
                    return
            else:
                return

        # 2. Enforce Server Access Password if locked
        skey = f"{srv['ip']}:{srv['port']}"
        if not self._prompt_and_verify_password(srv, force_prompt=False):
            return

        # 3. Verify account login for selected server
        sess = self.sessions.get(skey)
        if not sess or not sess.get("token"):
            messagebox.showinfo(self._t("dlg_auth_title"), self._t("dlg_auth_msg", name=srv["name"]))
            self._switch_page("account")
            return

        self._is_launching = True
        self.play_btn.config(state="disabled", text=self._t("btn_connecting"))
        self.status_bar.config(text=self._t("status_connecting", skey=skey), fg=WARN_AMBER)
        pw_hdrs = self._pw_headers(skey)

        def _launch_worker():
            try:
                code, res = http_json(
                    f"http://{skey}/api/server/set_active_player",
                    method="POST",
                    payload={
                        "token": sess["token"],
                        "preferred_modes": self._current_mode_list(),
                        "preferred_maps": list(self.pref_maps_selected),
                    },
                    headers=pw_hdrs,
                    timeout=4.0,
                )
                if code == 403 and res.get("error") == "server_password_required":
                    def _ask_pw():
                        self._is_launching = False
                        self.play_btn.config(state="normal", text=self._t("btn_play"))
                        self.server_passwords.pop(skey, None)
                        save_server_passwords(self.server_passwords)
                        if self._prompt_and_verify_password(srv, force_prompt=True):
                            self._on_play_clicked()

                    self.root.after(0, _ask_pw)
                    return

                if code == 401:
                    def _reauth():
                        self._is_launching = False
                        self.sessions.pop(skey, None)
                        save_sessions(self.sessions)
                        self._update_selected_banner()
                        self.play_btn.config(state="normal", text=self._t("btn_play"))
                        self.status_bar.config(text=self._t("status_reauth"), fg=WARN_AMBER)
                        self._switch_page("account")
                        messagebox.showwarning(self._t("dlg_reauth_title"), self._t("dlg_reauth_msg", skey=skey))

                    self.root.after(0, _reauth)
                    return
                if code == 429:
                    dur = self._format_retry_duration(int(res.get("retry_after", 300)))
                    raise RuntimeError(self._t("rate_limited_msg", dur=dur))
                if code != 200:
                    raise RuntimeError(self._t("err_srv_unavail", skey=skey, msg=res.get("message", f"HTTP {code}")))

                self.root.after(0, lambda s_rec=srv: self._record_server_history(s_rec))
                skip_welcome = bool(res.get("onboarding_seen", True))
                mounted_mods = sync_server_mods(
                    game_dir=gdir,
                    server_ip=srv["ip"],
                    server_port=int(srv["port"]),
                    progress_cb=lambda m: self.root.after(0, lambda msg=m: self.status_bar.config(text=msg, fg=GOLD_LIGHT)),
                    ui_lang=self.lang,
                )

                meta_srv = self.server_meta_cache.get(skey) or {}
                voice_port = int(((meta_srv.get("ports") or {}).get("voice_udp")) or 55565)
                gl_code = self.game_lang.upper()
                self.root.after(0, lambda: self.status_bar.config(text=self._t("status_launching", lang=gl_code), fg=OK_GREEN))
                launch_arena_client(
                    game_dir=gdir,
                    token=sess["token"],
                    username=sess.get("username", "Commander"),
                    server_ip=srv["ip"],
                    server_port=int(srv["port"]),
                    skip_welcome=skip_welcome,
                    mod_packs=mounted_mods,
                    voice_udp_port=voice_port,
                    game_language=self.game_lang,
                )

                def _ok(m_cnt=len(mounted_mods)):
                    self._is_launching = False
                    self.play_btn.config(state="normal", text=self._t("btn_play"))
                    self._refresh_game_lang_ui()
                    mod_msg = self._t("status_mods_suffix", cnt=m_cnt) if m_cnt else ""
                    self.status_bar.config(text=self._t("status_launched", skey=skey, lang=gl_code, mods=mod_msg), fg=OK_GREEN)

                self.root.after(0, _ok)
            except Exception as ex:
                err_text = str(ex)

                def _fail(msg=err_text):
                    self._is_launching = False
                    self.play_btn.config(state="normal", text=self._t("btn_play"))
                    self.status_bar.config(text=self._t("status_launch_err", msg=msg), fg=ERR_RED)
                    messagebox.showerror(self._t("dlg_launch_err_title"), msg)

                self.root.after(0, _fail)

        threading.Thread(target=_launch_worker, daemon=True).start()


def main():
    enable_high_dpi()
    root = tk.Tk()
    TWALauncherApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

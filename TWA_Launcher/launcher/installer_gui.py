r"""
Total War: Arena — Auto-Finding Game Installer & Client Patcher Wizard
(`launcher/installer_gui.py`)

Features:
  - Instant Russian (default) / English language switcher right at setup time (persisted to Launcher config)
  - In-game language choice (Russian UI localization pack / Original English), switchable anytime in Launcher
  - Automatically scans local dirs, Steam libraries, Windows Registry & all drives for `Arena.exe`
  - Safely backs up vanilla files (`.orig.bak`) and applies verified SHA-256 binary patch in 1 click
  - Saves detected `game_dir`, language preferences & default server into `%APPDATA%\TWA_OpenLauncher\`
  - Creates Desktop & Start Menu shortcuts with the imperial Roman shield icon
"""

import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

if not getattr(sys, "frozen", False):
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)

from launcher.game_patcher import (
    apply_client_patch,
    create_windows_shortcut,
    ensure_es_loc_pack_installed,
    ensure_ru_loc_pack_installed,
    find_game_installations,
    inspect_client_patch_status,
    is_valid_game_dir,
    restore_vanilla_backup,
)
from launcher.i18n import normalize_lang, t
from launcher.paths import (
    apply_dark_titlebar,
    enable_high_dpi,
    get_app_dir,
    get_icon_path,
    is_frozen,
    load_launcher_config,
    load_servers,
    save_launcher_config,
    save_servers,
)
from launcher.updater import clean_relaunch_env

BG_DARK = "#0c0f15"
BG_PANEL = "#141923"
BG_CARD = "#1b212e"
BG_INPUT = "#0a0d13"
GOLD = "#d4af37"
GOLD_LIGHT = "#f3d26a"
TEXT_MAIN = "#f0ece2"
TEXT_MUTED = "#8f9bb0"
OK_GREEN = "#38c172"
WARN_AMBER = "#e6a23c"
ERR_RED = "#e05656"
BORDER = "#2a3244"


class InstallerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_launcher_config()
        self.lang = normalize_lang(self.cfg.get("language", "ru"))
        self.game_lang = normalize_lang(self.cfg.get("game_language", self.lang))
        self._game_lang_touched = False

        self.root.title(self._t("app_title_installer"))
        self.root.geometry("900x760")
        self.root.minsize(840, 690)
        self.root.configure(bg=BG_DARK)

        ico = get_icon_path()
        if ico:
            try:
                self.root.iconbitmap(ico)
            except Exception:
                pass

        self.game_dir_var = tk.StringVar(value=self.cfg.get("game_dir", ""))
        self.server_var = tk.StringVar(value=self.cfg.get("last_server", "127.0.0.1:8000"))
        self.patch_var = tk.BooleanVar(value=True)
        self.ru_loc_var = tk.BooleanVar(value=True)
        self.desktop_var = tk.BooleanVar(value=True)
        self.startmenu_var = tk.BooleanVar(value=True)
        self.installed_ok = False
        self.installing = False

        self._setup_styles()
        self._build_ui()
        self._apply_translations()
        apply_dark_titlebar(self.root)
        self._start_auto_scan()

    def _t(self, key: str, **kwargs) -> str:
        return t(self.lang, key, **kwargs)

    def _setup_styles(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure("TCombobox", fieldbackground=BG_INPUT, background=BG_CARD, foreground=TEXT_MAIN, bordercolor=BORDER, arrowcolor=GOLD)
        st.map("TCombobox", fieldbackground=[("readonly", BG_INPUT)], selectbackground=[("readonly", BG_CARD)], selectforeground=[("readonly", TEXT_MAIN)])

    def _build_ui(self):
        # Header Banner
        hdr = tk.Frame(self.root, bg=BG_PANEL)
        hdr.pack(fill="x", side="top")
        tk.Frame(self.root, bg=GOLD, height=2).pack(fill="x", side="top")

        h_in = tk.Frame(hdr, bg=BG_PANEL)
        h_in.pack(fill="x", padx=24, pady=14)

        h_left = tk.Frame(h_in, bg=BG_PANEL)
        h_left.pack(side="left", fill="x", expand=True)
        self.hdr_title_lbl = tk.Label(h_left, font=("Segoe UI", 16, "bold"), bg=BG_PANEL, fg=GOLD_LIGHT)
        self.hdr_title_lbl.pack(anchor="w")
        self.hdr_sub_lbl = tk.Label(h_left, font=("Segoe UI", 10), bg=BG_PANEL, fg=TEXT_MUTED)
        self.hdr_sub_lbl.pack(anchor="w", pady=(4, 0))

        # Top-right Language Switcher (RU | EN | ES)
        h_right = tk.Frame(h_in, bg=BG_PANEL)
        h_right.pack(side="right", anchor="ne", pady=2)
        self.hdr_lang_lbl = tk.Label(h_right, font=("Segoe UI", 9), bg=BG_PANEL, fg=TEXT_MUTED)
        self.hdr_lang_lbl.pack(side="left", padx=(0, 6))
        self.btn_ui_ru = tk.Button(
            h_right, text="RU", command=lambda: self._set_ui_lang("ru"),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=9, pady=4, cursor="hand2"
        )
        self.btn_ui_ru.pack(side="left", padx=(0, 3))
        self.btn_ui_en = tk.Button(
            h_right, text="EN", command=lambda: self._set_ui_lang("en"),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=9, pady=4, cursor="hand2"
        )
        self.btn_ui_en.pack(side="left", padx=(0, 3))
        self.btn_ui_es = tk.Button(
            h_right, text="ES", command=lambda: self._set_ui_lang("es"),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=9, pady=4, cursor="hand2"
        )
        self.btn_ui_es.pack(side="left")

        # Bottom Action Bar (pack BEFORE expanding body!)
        foot = tk.Frame(self.root, bg=BG_PANEL)
        foot.pack(fill="x", side="bottom")
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x", side="bottom")

        f_in = tk.Frame(foot, bg=BG_PANEL)
        f_in.pack(fill="x", padx=24, pady=14)

        self.restore_btn = tk.Button(
            f_in, command=self._on_restore,
            bg=BG_CARD, fg=TEXT_MUTED, activebackground="#273044", activeforeground="#fff",
            relief="flat", font=("Segoe UI", 10), padx=16, pady=8, cursor="hand2"
        )
        self.restore_btn.pack(side="left")

        self.main_btn = tk.Button(
            f_in, command=self._on_install,
            bg=GOLD, fg="#12100a", activebackground=GOLD_LIGHT, activeforeground="#000",
            relief="flat", font=("Segoe UI", 11, "bold"), padx=28, pady=9, cursor="hand2"
        )
        self.main_btn.pack(side="right")

        body = tk.Frame(self.root, bg=BG_DARK)
        body.pack(fill="both", expand=True, padx=24, pady=14)

        # Card 1: Game folder auto-detection
        c1 = tk.Frame(body, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        c1.pack(fill="x", pady=(0, 12))
        c1_in = tk.Frame(c1, bg=BG_PANEL)
        c1_in.pack(fill="x", padx=16, pady=12)

        self.c1_title_lbl = tk.Label(c1_in, font=("Segoe UI", 11, "bold"), bg=BG_PANEL, fg=GOLD)
        self.c1_title_lbl.pack(anchor="w")

        r1 = tk.Frame(c1_in, bg=BG_PANEL)
        r1.pack(fill="x", pady=(8, 6))
        self.dir_combo = ttk.Combobox(r1, textvariable=self.game_dir_var, font=("Segoe UI", 10))
        self.dir_combo.pack(side="left", fill="x", expand=True, ipady=3)
        self.dir_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_status())
        self.dir_combo.bind("<FocusOut>", lambda _e: self._refresh_status())

        self.find_btn = tk.Button(
            r1, command=self._start_auto_scan,
            bg=BG_CARD, fg=GOLD_LIGHT, activebackground="#273044", activeforeground="#fff",
            relief="flat", font=("Segoe UI", 10, "bold"), padx=12, pady=4, cursor="hand2"
        )
        self.find_btn.pack(side="left", padx=(8, 0))
        self.browse_btn = tk.Button(
            r1, command=self._browse_dir,
            bg=BG_CARD, fg=TEXT_MAIN, activebackground="#273044", activeforeground="#fff",
            relief="flat", font=("Segoe UI", 10), padx=12, pady=4, cursor="hand2"
        )
        self.browse_btn.pack(side="left", padx=(6, 0))

        self.status_lbl = tk.Label(c1_in, font=("Segoe UI", 9), bg=BG_PANEL, fg=TEXT_MUTED, anchor="w", justify="left")
        self.status_lbl.pack(fill="x")

        # Card 2: Language, Server & Install Options
        c2 = tk.Frame(body, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        c2.pack(fill="x", pady=(0, 12))
        c2_in = tk.Frame(c2, bg=BG_PANEL)
        c2_in.pack(fill="x", padx=16, pady=12)

        self.c2_title_lbl = tk.Label(c2_in, font=("Segoe UI", 11, "bold"), bg=BG_PANEL, fg=GOLD)
        self.c2_title_lbl.pack(anchor="w")

        # Language row inside Card 2 (Launcher UI lang + Game Client lang)
        rlang = tk.Frame(c2_in, bg=BG_PANEL)
        rlang.pack(fill="x", pady=(8, 6))

        self.ui_lang_lbl = tk.Label(rlang, font=("Segoe UI", 10), bg=BG_PANEL, fg=TEXT_MAIN)
        self.ui_lang_lbl.pack(side="left")
        self.btn_c2_ru = tk.Button(
            rlang, text="Русский", command=lambda: self._set_ui_lang("ru"),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=4, cursor="hand2"
        )
        self.btn_c2_ru.pack(side="left", padx=(8, 4))
        self.btn_c2_en = tk.Button(
            rlang, text="English", command=lambda: self._set_ui_lang("en"),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=4, cursor="hand2"
        )
        self.btn_c2_en.pack(side="left", padx=(0, 4))
        self.btn_c2_es = tk.Button(
            rlang, text="Español", command=lambda: self._set_ui_lang("es"),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=4, cursor="hand2"
        )
        self.btn_c2_es.pack(side="left", padx=(0, 18))

        self.game_lang_lbl = tk.Label(rlang, font=("Segoe UI", 10), bg=BG_PANEL, fg=TEXT_MAIN)
        self.game_lang_lbl.pack(side="left")
        self.btn_gl_ru = tk.Button(
            rlang, text="Русский (RU)", command=lambda: self._set_game_lang("ru", user_clicked=True),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=4, cursor="hand2"
        )
        self.btn_gl_ru.pack(side="left", padx=(8, 4))
        self.btn_gl_en = tk.Button(
            rlang, text="English (EN)", command=lambda: self._set_game_lang("en", user_clicked=True),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=4, cursor="hand2"
        )
        self.btn_gl_en.pack(side="left", padx=(0, 4))
        self.btn_gl_es = tk.Button(
            rlang, text="Español (ES)", command=lambda: self._set_game_lang("es", user_clicked=True),
            relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=4, cursor="hand2"
        )
        self.btn_gl_es.pack(side="left")

        r2 = tk.Frame(c2_in, bg=BG_PANEL)
        r2.pack(fill="x", pady=(6, 8))
        self.srv_lbl = tk.Label(r2, font=("Segoe UI", 10), bg=BG_PANEL, fg=TEXT_MAIN)
        self.srv_lbl.pack(side="left")
        tk.Entry(
            r2, textvariable=self.server_var, width=24,
            bg=BG_INPUT, fg="#fff", insertbackground=GOLD, relief="flat",
            highlightbackground=BORDER, highlightthickness=1, font=("Segoe UI", 10)
        ).pack(side="left", padx=(10, 12), ipady=3)
        self.srv_hint_lbl = tk.Label(r2, font=("Segoe UI", 9), bg=BG_PANEL, fg=TEXT_MUTED)
        self.srv_hint_lbl.pack(side="left")

        self.chk_patch = tk.Checkbutton(
            c2_in, variable=self.patch_var, bg=BG_PANEL, fg=TEXT_MAIN, selectcolor=BG_INPUT,
            activebackground=BG_PANEL, activeforeground="#fff", font=("Segoe UI", 10), anchor="w"
        )
        self.chk_patch.pack(fill="x", pady=1)

        self.chk_ru_loc = tk.Checkbutton(
            c2_in, variable=self.ru_loc_var, bg=BG_PANEL, fg=TEXT_MAIN, selectcolor=BG_INPUT,
            activebackground=BG_PANEL, activeforeground="#fff", font=("Segoe UI", 10), anchor="w"
        )
        self.chk_ru_loc.pack(fill="x", pady=1)

        self.chk_desktop = tk.Checkbutton(
            c2_in, variable=self.desktop_var, bg=BG_PANEL, fg=TEXT_MAIN, selectcolor=BG_INPUT,
            activebackground=BG_PANEL, activeforeground="#fff", font=("Segoe UI", 10), anchor="w"
        )
        self.chk_desktop.pack(fill="x", pady=1)

        self.chk_startmenu = tk.Checkbutton(
            c2_in, variable=self.startmenu_var, bg=BG_PANEL, fg=TEXT_MAIN, selectcolor=BG_INPUT,
            activebackground=BG_PANEL, activeforeground="#fff", font=("Segoe UI", 10), anchor="w"
        )
        self.chk_startmenu.pack(fill="x", pady=1)

        # Card 3: Progress Log
        c3 = tk.Frame(body, bg=BG_PANEL, highlightbackground=BORDER, highlightthickness=1)
        c3.pack(fill="both", expand=True)
        c3_in = tk.Frame(c3, bg=BG_PANEL)
        c3_in.pack(fill="both", expand=True, padx=14, pady=10)
        self.log_title_lbl = tk.Label(c3_in, font=("Segoe UI", 10, "bold"), bg=BG_PANEL, fg=TEXT_MUTED)
        self.log_title_lbl.pack(anchor="w", pady=(0, 4))
        self.log_box = tk.Text(
            c3_in, height=6, bg=BG_INPUT, fg="#d7dce6", font=("Consolas", 9),
            relief="flat", state="disabled", wrap="word", padx=8, pady=6
        )
        self.log_box.pack(fill="both", expand=True)

    def _style_toggle(self, btn: tk.Button, active: bool):
        if active:
            btn.config(bg="#2b2412", fg=GOLD_LIGHT, highlightbackground=GOLD, highlightthickness=1)
        else:
            btn.config(bg=BG_CARD, fg=TEXT_MUTED, highlightthickness=0)

    def _set_ui_lang(self, lang: str):
        self.lang = normalize_lang(lang)
        if not self._game_lang_touched:
            self.game_lang = self.lang
        self._apply_translations()
        self._refresh_status()

    def _set_game_lang(self, glang: str, user_clicked: bool = False):
        self.game_lang = normalize_lang(glang)
        if user_clicked:
            self._game_lang_touched = True
        self._style_toggle(self.btn_gl_ru, self.game_lang == "ru")
        self._style_toggle(self.btn_gl_en, self.game_lang == "en")
        self._style_toggle(self.btn_gl_es, self.game_lang == "es")

    def _apply_translations(self):
        self.root.title(self._t("app_title_installer"))
        self.hdr_title_lbl.config(text=self._t("hdr_installer"))
        self.hdr_sub_lbl.config(text=self._t("subtitle_installer"))
        self.hdr_lang_lbl.config(text=self._t("lang_label"))

        self._style_toggle(self.btn_ui_ru, self.lang == "ru")
        self._style_toggle(self.btn_ui_en, self.lang == "en")
        self._style_toggle(self.btn_ui_es, self.lang == "es")
        self._style_toggle(self.btn_c2_ru, self.lang == "ru")
        self._style_toggle(self.btn_c2_en, self.lang == "en")
        self._style_toggle(self.btn_c2_es, self.lang == "es")
        self._style_toggle(self.btn_gl_ru, self.game_lang == "ru")
        self._style_toggle(self.btn_gl_en, self.game_lang == "en")
        self._style_toggle(self.btn_gl_es, self.game_lang == "es")

        self.c1_title_lbl.config(text=self._t("inst_c1_title"))
        self.find_btn.config(text=self._t("inst_btn_find"))
        self.browse_btn.config(text=self._t("btn_browse"))

        self.c2_title_lbl.config(text=self._t("inst_c2_title"))
        self.ui_lang_lbl.config(text=self._t("inst_ui_lang_lbl"))
        self.game_lang_lbl.config(text=self._t("inst_game_lang_lbl"))
        self.btn_gl_ru.config(text=self._t("glang_ru_btn"))
        self.btn_gl_en.config(text=self._t("glang_en_btn"))
        self.btn_gl_es.config(text=self._t("glang_es_btn"))
        self.srv_lbl.config(text=self._t("inst_srv_lbl"))
        self.srv_hint_lbl.config(text=self._t("inst_srv_hint"))

        self.chk_patch.config(text=self._t("inst_chk_patch"))
        self.chk_ru_loc.config(text=self._t("inst_chk_ru_loc"))
        self.chk_desktop.config(text=self._t("inst_chk_desktop"))
        self.chk_startmenu.config(text=self._t("inst_chk_startmenu"))
        self.log_title_lbl.config(text=self._t("inst_log_title"))
        self.restore_btn.config(text=self._t("inst_btn_restore"))

        if self.installed_ok:
            self.main_btn.config(text=self._t("inst_btn_launch"), bg=OK_GREEN, fg="#08160d")
        elif self.installing:
            self.main_btn.config(text=self._t("inst_btn_installing"))
        else:
            self.main_btn.config(text=self._t("inst_btn_install"), bg=GOLD, fg="#12100a")

    def _append_log(self, line: str):
        def _do():
            self.log_box.config(state="normal")
            self.log_box.insert("end", line + "\n")
            self.log_box.see("end")
            self.log_box.config(state="disabled")

        self.root.after(0, _do)

    def _browse_dir(self):
        chosen = filedialog.askdirectory(title=self._t("dlg_browse_title"))
        if chosen:
            self.game_dir_var.set(os.path.normpath(chosen))
            self._refresh_status()

    def _start_auto_scan(self):
        self.status_lbl.config(text=self._t("inst_scanning_full"), fg=WARN_AMBER)

        def _worker():
            found = find_game_installations(progress_cb=lambda m: self.root.after(0, lambda msg=m: self.status_lbl.config(text=msg, fg=WARN_AMBER)))

            def _done():
                self.dir_combo["values"] = found
                if found:
                    cur = self.game_dir_var.get().strip()
                    if not is_valid_game_dir(cur):
                        self.game_dir_var.set(found[0])
                    self._append_log(self._t("inst_log_found", paths=", ".join(found)))
                else:
                    self._append_log(self._t("inst_log_not_found"))
                self._refresh_status()

            self.root.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _refresh_status(self):
        gdir = self.game_dir_var.get().strip()
        if not is_valid_game_dir(gdir):
            self.status_lbl.config(text=self._t("inst_status_invalid"), fg=ERR_RED)
            return
        st = inspect_client_patch_status(gdir)
        g_map = {
            "patched": self._t("inst_dll_patched"),
            "vanilla": self._t("inst_dll_vanilla"),
            "foreign_migratable": self._t("inst_dll_foreign"),
            "custom": self._t("inst_dll_custom"),
        }
        comp_ok = sum(1 for v in st["companions"].values() if v == "installed")
        comp_tot = len(st["companions"])
        summary = self._t(
            "inst_status_summary",
            dll=g_map.get(st["game_dll"], st["game_dll"]),
            ok=comp_ok,
            tot=comp_tot,
            sc=self._t("inst_yes") if st["stack_config"] else self._t("inst_no"),
        )
        if st["ready"]:
            self.status_lbl.config(text=self._t("inst_status_ready", summary=summary), fg=OK_GREEN)
        elif st["game_dll"] == "custom":
            self.status_lbl.config(text="⚠ " + summary, fg=ERR_RED)
        else:
            self.status_lbl.config(text="● " + summary, fg=WARN_AMBER)

    def _parse_server(self) -> tuple[str, int]:
        raw = self.server_var.get().strip() or "127.0.0.1:8000"
        raw = raw.replace("http://", "").replace("https://", "").rstrip("/")
        if ":" in raw:
            h, p = raw.rsplit(":", 1)
            return h.strip() or "127.0.0.1", int(p) if p.isdigit() else 8000
        return raw, 8000

    def _on_install(self):
        if self.installed_ok:
            self._launch_launcher_and_exit()
            return

        gdir = self.game_dir_var.get().strip()
        if not is_valid_game_dir(gdir):
            messagebox.showerror(self._t("inst_nodir_title"), self._t("inst_nodir_msg"))
            return

        srv_ip, srv_port = self._parse_server()
        self.installing = True
        self.main_btn.config(state="disabled", text=self._t("inst_btn_installing"))

        def _worker():
            try:
                if self.patch_var.get():
                    apply_client_patch(gdir, srv_ip, srv_port, progress_cb=self._append_log)

                if self.ru_loc_var.get() or self.game_lang == "ru":
                    installed_ru = ensure_ru_loc_pack_installed(gdir)
                    if installed_ru:
                        self._append_log(self._t("inst_log_ru_pack"))
                if self.ru_loc_var.get() or self.game_lang == "es":
                    installed_es = ensure_es_loc_pack_installed(gdir)
                    if installed_es:
                        self._append_log(self._t("inst_log_es_pack"))

                # Save launcher configuration, language preferences & default server
                cfg = load_launcher_config()
                cfg["game_dir"] = os.path.abspath(gdir)
                cfg["last_server"] = f"{srv_ip}:{srv_port}"
                cfg["language"] = self.lang
                cfg["game_language"] = self.game_lang
                save_launcher_config(cfg)

                servers = load_servers()
                if not any(s.get("ip") == srv_ip and int(s.get("port", 8000)) == srv_port for s in servers):
                    servers.insert(0, {"name": self._t("srv_generic", ip=srv_ip), "ip": srv_ip, "port": srv_port})
                    save_servers(servers)
                self._append_log(self._t("inst_log_saved", ui_lang=self.lang.upper(), game_lang=self.game_lang.upper()))

                app_dir = get_app_dir()
                exe_cand = os.path.join(app_dir, "TWA_Launcher.exe")
                bat_cand = os.path.join(app_dir, "Start_Launcher.bat")
                target = exe_cand if os.path.isfile(exe_cand) else bat_cand

                if os.path.isfile(target):
                    if self.desktop_var.get():
                        desk = os.path.join(os.path.expanduser("~"), "Desktop", "Total War Arena Launcher.lnk")
                        create_windows_shortcut(desk, target, app_dir)
                        self._append_log(self._t("inst_log_desk", path=desk))
                    if self.startmenu_var.get():
                        sm = os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Total War Arena\Total War Arena Launcher.lnk")
                        create_windows_shortcut(sm, target, app_dir)
                        self._append_log(self._t("inst_log_sm"))

                def _finish():
                    self.installing = False
                    self.installed_ok = True
                    self._refresh_status()
                    self.main_btn.config(state="normal", text=self._t("inst_btn_launch"), bg=OK_GREEN, fg="#08160d")
                    messagebox.showinfo(self._t("inst_done_title"), self._t("inst_done_msg"))

                self.root.after(0, _finish)
            except Exception as ex:
                err_text = str(ex)
                self._append_log(f"[ERROR] {err_text}")

                def _err(msg=err_text):
                    self.installing = False
                    self.main_btn.config(state="normal", text=self._t("inst_btn_install"), bg=GOLD, fg="#12100a")
                    messagebox.showerror(self._t("inst_err_title"), msg)

                self.root.after(0, _err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_restore(self):
        gdir = self.game_dir_var.get().strip()
        if not is_valid_game_dir(gdir):
            messagebox.showwarning(self._t("dlg_nodir_title"), self._t("dlg_nodir_msg"))
            return
        if not messagebox.askyesno(self._t("dlg_restore_title"), self._t("inst_restore_ask")):
            return
        try:
            restore_vanilla_backup(gdir, progress_cb=self._append_log)
            self._refresh_status()
            messagebox.showinfo(self._t("dlg_done_title"), self._t("dlg_restore_ok"))
        except Exception as ex:
            messagebox.showerror(self._t("dlg_err_title"), str(ex))

    def _launch_launcher_and_exit(self):
        app_dir = get_app_dir()
        exe_cand = os.path.join(app_dir, "TWA_Launcher.exe")
        env = clean_relaunch_env()
        if os.path.isfile(exe_cand):
            subprocess.Popen([exe_cand], cwd=app_dir, env=env)
        elif not is_frozen():
            subprocess.Popen([sys.executable, os.path.join(app_dir, "launcher", "launcher_gui.py")], cwd=app_dir, env=env)
        self.root.destroy()


def main():
    enable_high_dpi()
    root = tk.Tk()
    InstallerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

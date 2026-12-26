"""
Nowoczesny, ciemny interfejs graficzny (CustomTkinter) dla launchera Minecraft: Java Edition.
Obsługuje przełączanie języka na żywo (PL / EN), konta Microsoft i offline (non-premium),
wybór wersji, ustawienia RAM i Javy, pobieranie plików oraz konsolę logów z limitem bufora.
"""

from __future__ import annotations

import os
import subprocess
import threading
import webbrowser
from tkinter import filedialog, messagebox
from typing import Any, Callable, Dict, Optional

import customtkinter as ctk

from auth import AuthError, DeviceCodeResponse, MicrosoftAuthManager
from config import ConfigManager, find_all_java_installations
from downloader import DownloadError, MinecraftDownloader
from i18n import tr
from runner import LaunchError, MinecraftRunner

# Paleta kolorów (ciemny motyw)
BG_APP = "#111318"
BG_SIDEBAR = "#181B22"
BG_CARD = "#1E222B"
BG_INPUT = "#151820"
BORDER_SUBTLE = "#2B303C"

ACCENT_GREEN = "#2E9E4F"
ACCENT_GREEN_HOVER = "#248540"
ACCENT_BLUE = "#3B82F6"
ACCENT_BLUE_HOVER = "#2563EB"
ACCENT_RED = "#DC2626"
ACCENT_RED_HOVER = "#B91C1C"

TEXT_PRIMARY = "#F3F4F6"
TEXT_MUTED = "#9CA3AF"
TEXT_DIM = "#6B7280"

MAX_CONSOLE_LINES = 800
MAX_MINI_LOG_LINES = 120


class DeviceCodeDialog(ctk.CTkToplevel):
    """Okno modalne wyświetlające link microsoft.com/link oraz kod do skopiowania."""

    def __init__(
        self,
        parent: ctk.CTk,
        device_code: DeviceCodeResponse,
        on_cancel: threading.Event,
        lang: str = "pl",
    ) -> None:
        super().__init__(parent)
        self._lang = lang
        self.title(tr(lang, "dlg_ms_title"))
        self.geometry("460x320")
        self.resizable(False, False)
        self.configure(fg_color=BG_CARD)
        self.transient(parent)
        self.grab_set()

        self._cancel_event = on_cancel
        self._device_code = device_code
        self.protocol("WM_DELETE_WINDOW", self._handle_cancel)

        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=24, pady=20)

        ctk.CTkLabel(
            container,
            text=tr(lang, "dlg_ms_heading"),
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(pady=(0, 8))

        ctk.CTkLabel(
            container,
            text=tr(lang, "dlg_ms_desc"),
            font=ctk.CTkFont(size=13),
            text_color=TEXT_MUTED,
            justify="center",
        ).pack(pady=(0, 12))

        link_frame = ctk.CTkFrame(container, fg_color=BG_INPUT, corner_radius=8)
        link_frame.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(
            link_frame,
            text=device_code.verification_uri,
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=ACCENT_BLUE,
        ).pack(side="left", padx=14, pady=10)
        ctk.CTkButton(
            link_frame,
            text=tr(lang, "btn_open_page"),
            width=110,
            height=30,
            fg_color=ACCENT_BLUE,
            hover_color=ACCENT_BLUE_HOVER,
            command=lambda: webbrowser.open(device_code.verification_uri),
        ).pack(side="right", padx=10, pady=8)

        code_frame = ctk.CTkFrame(container, fg_color=BG_INPUT, corner_radius=8)
        code_frame.pack(fill="x", pady=(0, 12))
        self.code_label = ctk.CTkLabel(
            code_frame,
            text=device_code.user_code,
            font=ctk.CTkFont(family="Consolas", size=24, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.code_label.pack(side="left", padx=16, pady=10)

        self.copy_btn = ctk.CTkButton(
            code_frame,
            text=tr(lang, "btn_copy_code"),
            width=110,
            height=32,
            fg_color="#2B303C",
            hover_color="#3A4150",
            command=self._copy_code,
        )
        self.copy_btn.pack(side="right", padx=10, pady=8)

        self.status_label = ctk.CTkLabel(
            container,
            text=tr(lang, "dlg_ms_waiting"),
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        )
        self.status_label.pack(pady=(2, 12))

        ctk.CTkButton(
            container,
            text=tr(lang, "btn_cancel_lower"),
            width=120,
            fg_color=ACCENT_RED,
            hover_color=ACCENT_RED_HOVER,
            command=self._handle_cancel,
        ).pack()

    def _copy_code(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self._device_code.user_code)
        self.copy_btn.configure(text=tr(self._lang, "btn_copied"))
        self.after(
            1500,
            lambda: self.copy_btn.configure(text=tr(self._lang, "btn_copy_code"))
            if self.winfo_exists()
            else None,
        )

    def set_status(self, text: str) -> None:
        if self.winfo_exists():
            self.status_label.configure(text=text)

    def _handle_cancel(self) -> None:
        self._cancel_event.set()
        if self.winfo_exists():
            self.destroy()


class OfflineLoginDialog(ctk.CTkToplevel):
    """Okno modalne do wpisania nicku dla konta offline (non-premium)."""

    def __init__(
        self,
        parent: ctk.CTk,
        on_submit: Callable[[str], Optional[str]],
        lang: str = "pl",
    ) -> None:
        super().__init__(parent)
        self.title(tr(lang, "dlg_off_title"))
        self.geometry("420x230")
        self.resizable(False, False)
        self.configure(fg_color=BG_CARD)
        self.transient(parent)
        self.grab_set()

        self._on_submit = on_submit

        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=24, pady=20)

        ctk.CTkLabel(
            container,
            text=tr(lang, "dlg_off_title"),
            font=ctk.CTkFont(size=19, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(pady=(0, 6))

        ctk.CTkLabel(
            container,
            text=tr(lang, "dlg_off_desc"),
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        ).pack(pady=(0, 12))

        self.nick_entry = ctk.CTkEntry(
            container,
            height=38,
            fg_color=BG_INPUT,
            border_color=BORDER_SUBTLE,
            placeholder_text=tr(lang, "dlg_off_placeholder"),
            font=ctk.CTkFont(size=14),
        )
        self.nick_entry.pack(fill="x", pady=(0, 6))
        self.nick_entry.bind("<Return>", lambda _e: self._submit())
        self.after(50, self.nick_entry.focus_set)

        self.error_label = ctk.CTkLabel(
            container,
            text="",
            font=ctk.CTkFont(size=11),
            text_color="#F87171",
            wraplength=360,
        )
        self.error_label.pack(pady=(0, 10))

        btn_row = ctk.CTkFrame(container, fg_color="transparent")
        btn_row.pack(fill="x")
        btn_row.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkButton(
            btn_row,
            text=tr(lang, "btn_login"),
            height=36,
            fg_color=ACCENT_GREEN,
            hover_color=ACCENT_GREEN_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._submit,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text=tr(lang, "btn_cancel_lower"),
            height=36,
            fg_color="#2B303C",
            hover_color="#3A4150",
            command=self.destroy,
        ).grid(row=0, column=1, sticky="ew", padx=(6, 0))

    def _submit(self) -> None:
        nick = self.nick_entry.get().strip()
        err = self._on_submit(nick)
        if err:
            self.error_label.configure(text=err)
        else:
            self.destroy()


class MinecraftLauncherApp(ctk.CTk):
    """Główne okno aplikacji launchera."""

    def __init__(self) -> None:
        super().__init__()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")

        # Moduły logiczne
        self.config_mgr = ConfigManager()
        saved_lang = str(self.config_mgr.get("language", "pl")).lower()
        self.lang: str = saved_lang if saved_lang in ("pl", "en") else "pl"

        self.title(tr(self.lang, "app_title"))
        self.geometry("980x640")
        self.minsize(860, 560)
        self.configure(fg_color=BG_APP)

        self.auth_mgr = MicrosoftAuthManager()
        self.downloader = MinecraftDownloader(
            instances_dir=self.config_mgr.instances_dir,
            libraries_dir=self.config_mgr.libraries_dir,
            assets_dir=self.config_mgr.assets_dir,
            max_workers=int(self.config_mgr.get("download_threads", 12)),
        )
        self.runner = MinecraftRunner()

        # Stan aplikacji
        self._manifest: Optional[Dict[str, Any]] = None
        self._versions_by_id: Dict[str, Dict[str, Any]] = {}
        self._is_busy = False
        self._current_view = "home"
        self._download_cancel_event: Optional[threading.Event] = None
        self._auth_cancel_event: Optional[threading.Event] = None
        self._device_dialog: Optional[DeviceCodeDialog] = None
        self._console_line_count = 0
        self._mini_log_line_count = 0

        self._build_layout()
        self._apply_language()
        self._show_view("home")

        # Załaduj manifest wersji w tle przy starcie
        self._load_versions_async()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------
    # Pomocnik tłumaczeń
    # ------------------------------------------------------------------

    def _t(self, key: str, **kwargs: object) -> str:
        return tr(self.lang, key, **kwargs)

    def _on_language_change(self, value: str) -> None:
        code = "en" if value.upper().startswith("EN") else "pl"
        if code == self.lang:
            return
        self.lang = code
        self.config_mgr.set("language", code)
        self._apply_language()

    def _apply_language(self) -> None:
        self.title(self._t("app_title"))
        self.brand_subtitle_label.configure(text=self._t("brand_subtitle"))

        self.nav_buttons["home"].configure(text=self._t("nav_home"))
        self.nav_buttons["settings"].configure(text=self._t("nav_settings"))
        self.nav_buttons["console"].configure(text=self._t("nav_console"))

        label_code = "EN" if self.lang == "en" else "PL"
        if self.sidebar_lang_switch.get() != label_code:
            self.sidebar_lang_switch.set(label_code)
        if self.settings_lang_switch.get() != label_code:
            self.settings_lang_switch.set(label_code)

        # Ekran główny
        self.hero_title_label.configure(text=self._t("hero_title"))
        self.hero_subtitle_label.configure(text=self._t("hero_subtitle"))
        self.version_header_label.configure(text=self._t("version_header"))
        self.refresh_versions_btn.configure(text=self._t("btn_refresh"))
        self.open_folder_btn.configure(text=self._t("btn_open_folder"))
        self.snapshot_switch.configure(text=self._t("switch_snapshots"))
        if not self._is_busy:
            self.play_btn.configure(text=self._t("btn_play"))
            if not self._manifest:
                self.status_label.configure(text=self._t("status_ready"))
        elif self.runner.is_running():
            self.play_btn.configure(text=self._t("btn_running"))
            self.cancel_btn.configure(text=self._t("btn_stop"))
        else:
            self.play_btn.configure(text=self._t("btn_preparing"))
            self.cancel_btn.configure(text=self._t("btn_cancel"))
        self.mini_log_header_label.configure(text=self._t("mini_log_header"))
        self.open_console_btn.configure(text=self._t("btn_open_console"))

        # Ustawienia
        self.settings_title_label.configure(text=self._t("settings_title"))
        self.settings_lang_label.configure(text=self._t("settings_lang_label"))
        self.ram_title_label.configure(text=self._t("settings_ram_label"))
        self.java_title_label.configure(text=self._t("settings_java_label"))
        self.java_entry.configure(placeholder_text=self._t("settings_java_placeholder"))
        self.java_browse_btn.configure(text=self._t("btn_browse"))
        self.java_detect_btn.configure(text=self._t("btn_detect"))
        self.java_hint_label.configure(text=self._t("settings_java_hint"))
        self.instances_title_label.configure(text=self._t("settings_instances_label"))
        self.settings_open_folder_btn.configure(text=self._t("btn_open_game_folder"))
        self.threads_title_label.configure(text=self._t("settings_threads_label"))
        self.settings_saved_label.configure(text=self._t("settings_autosave_hint"))

        # Konsola
        self.console_title_label.configure(text=self._t("console_title"))
        self.copy_logs_btn.configure(text=self._t("btn_copy_logs"))
        self.clear_logs_btn.configure(text=self._t("btn_clear"))

        # Karta konta
        self._refresh_account_ui()

    # ------------------------------------------------------------------
    # Budowa interfejsu
    # ------------------------------------------------------------------

    def _build_layout(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # ---------------- PANEL BOCZNY ----------------
        self.sidebar = ctk.CTkFrame(
            self,
            width=245,
            corner_radius=0,
            fg_color=BG_SIDEBAR,
            border_width=0,
        )
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_rowconfigure(5, weight=1)

        # Logo / tytuł
        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=20, pady=(24, 16))
        ctk.CTkLabel(
            brand,
            text="Endstone",
            font=ctk.CTkFont(size=24, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(anchor="w")
        self.brand_subtitle_label = ctk.CTkLabel(
            brand,
            text=self._t("brand_subtitle"),
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        )
        self.brand_subtitle_label.pack(anchor="w", pady=(2, 0))

        # Nawigacja
        self.nav_buttons: Dict[str, ctk.CTkButton] = {}
        for idx, key in enumerate(("home", "settings", "console"), start=1):
            btn = ctk.CTkButton(
                self.sidebar,
                text=self._t(f"nav_{key}"),
                height=40,
                anchor="w",
                font=ctk.CTkFont(size=14, weight="bold"),
                corner_radius=8,
                fg_color="transparent",
                hover_color="#252A36",
                text_color=TEXT_MUTED,
                command=lambda k=key: self._show_view(k),
            )
            btn.grid(row=idx, column=0, sticky="ew", padx=14, pady=4)
            self.nav_buttons[key] = btn

        # Przełącznik języka w panelu bocznym
        self.sidebar_lang_switch = ctk.CTkSegmentedButton(
            self.sidebar,
            values=["PL", "EN"],
            height=30,
            font=ctk.CTkFont(size=12, weight="bold"),
            selected_color=ACCENT_BLUE,
            selected_hover_color=ACCENT_BLUE_HOVER,
            unselected_color=BG_CARD,
            unselected_hover_color="#2B303C",
            command=self._on_language_change,
        )
        self.sidebar_lang_switch.grid(row=4, column=0, sticky="ew", padx=14, pady=(14, 0))
        self.sidebar_lang_switch.set("EN" if self.lang == "en" else "PL")

        # Karta konta na dole panelu bocznego
        self.account_card = ctk.CTkFrame(
            self.sidebar,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        self.account_card.grid(row=6, column=0, sticky="ew", padx=14, pady=18)

        self.account_card_title = ctk.CTkLabel(
            self.account_card,
            text=self._t("account_header_none"),
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=TEXT_DIM,
        )
        self.account_card_title.pack(anchor="w", padx=14, pady=(12, 2))

        self.account_name_label = ctk.CTkLabel(
            self.account_card,
            text=self._t("account_logged_out"),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.account_name_label.pack(anchor="w", padx=14)

        self.account_sub_label = ctk.CTkLabel(
            self.account_card,
            text=self._t("account_login_prompt"),
            font=ctk.CTkFont(size=11),
            text_color=TEXT_MUTED,
        )
        self.account_sub_label.pack(anchor="w", padx=14, pady=(0, 10))

        self.account_action_btn = ctk.CTkButton(
            self.account_card,
            text=self._t("account_btn_ms"),
            height=34,
            fg_color=ACCENT_BLUE,
            hover_color=ACCENT_BLUE_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_account_button,
        )
        self.account_action_btn.pack(fill="x", padx=12, pady=(0, 6))

        self.offline_login_btn = ctk.CTkButton(
            self.account_card,
            text=self._t("account_btn_offline"),
            height=32,
            fg_color="#2B303C",
            hover_color="#3A4150",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._open_offline_login,
        )
        self.offline_login_btn.pack(fill="x", padx=12, pady=(0, 12))

        # ---------------- GŁÓWNY OBSZAR ----------------
        self.content_area = ctk.CTkFrame(self, fg_color=BG_APP, corner_radius=0)
        self.content_area.grid(row=0, column=1, sticky="nsew", padx=24, pady=20)
        self.content_area.grid_rowconfigure(0, weight=1)
        self.content_area.grid_columnconfigure(0, weight=1)

        self.views: Dict[str, ctk.CTkFrame] = {
            "home": self._build_home_view(),
            "settings": self._build_settings_view(),
            "console": self._build_console_view(),
        }

    def _build_home_view(self) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self.content_area, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(2, weight=1)

        # Górny baner powitalny
        hero = ctk.CTkFrame(
            frame,
            fg_color=BG_CARD,
            corner_radius=14,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        hero.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        hero.grid_columnconfigure(0, weight=1)

        self.hero_title_label = ctk.CTkLabel(
            hero,
            text=self._t("hero_title"),
            font=ctk.CTkFont(size=26, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.hero_title_label.grid(row=0, column=0, sticky="w", padx=22, pady=(20, 4))

        self.hero_subtitle_label = ctk.CTkLabel(
            hero,
            text=self._t("hero_subtitle"),
            font=ctk.CTkFont(size=13),
            text_color=TEXT_MUTED,
        )
        self.hero_subtitle_label.grid(row=1, column=0, sticky="w", padx=22, pady=(0, 18))

        # Karta wyboru wersji i uruchamiania
        launch_card = ctk.CTkFrame(
            frame,
            fg_color=BG_CARD,
            corner_radius=14,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        launch_card.grid(row=1, column=0, sticky="ew", pady=(0, 16))
        launch_card.grid_columnconfigure(0, weight=1)

        self.version_header_label = ctk.CTkLabel(
            launch_card,
            text=self._t("version_header"),
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=TEXT_DIM,
        )
        self.version_header_label.grid(row=0, column=0, columnspan=2, sticky="w", padx=22, pady=(18, 6))

        controls_row = ctk.CTkFrame(launch_card, fg_color="transparent")
        controls_row.grid(row=1, column=0, columnspan=2, sticky="ew", padx=22, pady=(0, 12))
        controls_row.grid_columnconfigure(0, weight=1)

        self.version_combo = ctk.CTkComboBox(
            controls_row,
            values=[self._t("version_loading")],
            height=38,
            font=ctk.CTkFont(size=14),
            fg_color=BG_INPUT,
            border_color=BORDER_SUBTLE,
            command=self._on_version_selected,
        )
        self.version_combo.grid(row=0, column=0, sticky="ew", padx=(0, 10))

        self.refresh_versions_btn = ctk.CTkButton(
            controls_row,
            text=self._t("btn_refresh"),
            width=92,
            height=38,
            fg_color="#2B303C",
            hover_color="#3A4150",
            command=self._load_versions_async,
        )
        self.refresh_versions_btn.grid(row=0, column=1, padx=(0, 10))

        self.open_folder_btn = ctk.CTkButton(
            controls_row,
            text=self._t("btn_open_folder"),
            width=120,
            height=38,
            fg_color="#2B303C",
            hover_color="#3A4150",
            command=self._open_game_folder,
        )
        self.open_folder_btn.grid(row=0, column=2)

        self.snapshot_var = ctk.BooleanVar(value=bool(self.config_mgr.get("show_snapshots", False)))
        self.snapshot_switch = ctk.CTkSwitch(
            launch_card,
            text=self._t("switch_snapshots"),
            variable=self.snapshot_var,
            font=ctk.CTkFont(size=13),
            progress_color=ACCENT_BLUE,
            command=self._on_toggle_snapshots,
        )
        self.snapshot_switch.grid(row=2, column=0, sticky="w", padx=22, pady=(0, 16))

        self.quick_info_label = ctk.CTkLabel(
            launch_card,
            text=f"RAM: {self.config_mgr.get('ram_gb', 4)} GB",
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        )
        self.quick_info_label.grid(row=2, column=1, sticky="e", padx=22, pady=(0, 16))

        # Duży przycisk GRAJ
        btn_row = ctk.CTkFrame(launch_card, fg_color="transparent")
        btn_row.grid(row=3, column=0, columnspan=2, sticky="ew", padx=22, pady=(0, 14))
        btn_row.grid_columnconfigure(0, weight=1)

        self.play_btn = ctk.CTkButton(
            btn_row,
            text=self._t("btn_play"),
            height=54,
            font=ctk.CTkFont(size=20, weight="bold"),
            corner_radius=10,
            fg_color=ACCENT_GREEN,
            hover_color=ACCENT_GREEN_HOVER,
            command=self._on_play_clicked,
        )
        self.play_btn.grid(row=0, column=0, sticky="ew")

        self.cancel_btn = ctk.CTkButton(
            btn_row,
            text=self._t("btn_cancel"),
            width=120,
            height=54,
            font=ctk.CTkFont(size=14, weight="bold"),
            corner_radius=10,
            fg_color=ACCENT_RED,
            hover_color=ACCENT_RED_HOVER,
            command=self._on_cancel_clicked,
        )

        self.status_label = ctk.CTkLabel(
            launch_card,
            text=self._t("status_ready"),
            font=ctk.CTkFont(size=12),
            text_color=TEXT_MUTED,
        )
        self.status_label.grid(row=4, column=0, columnspan=2, sticky="w", padx=22, pady=(0, 6))

        self.progress_bar = ctk.CTkProgressBar(
            launch_card,
            height=10,
            corner_radius=5,
            fg_color=BG_INPUT,
            progress_color=ACCENT_GREEN,
        )
        self.progress_bar.grid(row=5, column=0, columnspan=2, sticky="ew", padx=22, pady=(0, 20))
        self.progress_bar.set(0.0)

        # Podgląd ostatnich logów na ekranie głównym
        preview_card = ctk.CTkFrame(
            frame,
            fg_color=BG_CARD,
            corner_radius=14,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        preview_card.grid(row=2, column=0, sticky="nsew")
        preview_card.grid_columnconfigure(0, weight=1)
        preview_card.grid_rowconfigure(1, weight=1)

        preview_header = ctk.CTkFrame(preview_card, fg_color="transparent")
        preview_header.grid(row=0, column=0, sticky="ew", padx=18, pady=(12, 6))
        self.mini_log_header_label = ctk.CTkLabel(
            preview_header,
            text=self._t("mini_log_header"),
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=TEXT_DIM,
        )
        self.mini_log_header_label.pack(side="left")

        self.open_console_btn = ctk.CTkButton(
            preview_header,
            text=self._t("btn_open_console"),
            height=26,
            width=150,
            font=ctk.CTkFont(size=11),
            fg_color="#2B303C",
            hover_color="#3A4150",
            command=lambda: self._show_view("console"),
        )
        self.open_console_btn.pack(side="right")

        self.mini_log_box = ctk.CTkTextbox(
            preview_card,
            font=ctk.CTkFont(family="Consolas", size=12),
            fg_color=BG_INPUT,
            text_color="#D1D5DB",
            border_width=0,
            wrap="word",
            state="disabled",
        )
        self.mini_log_box.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 14))

        return frame

    def _build_settings_view(self) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self.content_area, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1)

        self.settings_title_label = ctk.CTkLabel(
            frame,
            text=self._t("settings_title"),
            font=ctk.CTkFont(size=24, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.settings_title_label.grid(row=0, column=0, sticky="w", pady=(0, 14))

        # --- Karta języka ---
        lang_card = ctk.CTkFrame(
            frame,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        lang_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        lang_card.grid_columnconfigure(0, weight=1)

        self.settings_lang_label = ctk.CTkLabel(
            lang_card,
            text=self._t("settings_lang_label"),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.settings_lang_label.grid(row=0, column=0, sticky="w", padx=20, pady=14)

        self.settings_lang_switch = ctk.CTkSegmentedButton(
            lang_card,
            values=["PL", "EN"],
            width=140,
            height=34,
            font=ctk.CTkFont(size=13, weight="bold"),
            selected_color=ACCENT_BLUE,
            selected_hover_color=ACCENT_BLUE_HOVER,
            unselected_color=BG_INPUT,
            unselected_hover_color="#2B303C",
            command=self._on_language_change,
        )
        self.settings_lang_switch.grid(row=0, column=1, padx=20, pady=14)
        self.settings_lang_switch.set("EN" if self.lang == "en" else "PL")

        # --- Karta RAM ---
        ram_card = ctk.CTkFrame(
            frame,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        ram_card.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        ram_card.grid_columnconfigure(0, weight=1)

        ram_header = ctk.CTkFrame(ram_card, fg_color="transparent")
        ram_header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 6))
        self.ram_title_label = ctk.CTkLabel(
            ram_header,
            text=self._t("settings_ram_label"),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.ram_title_label.pack(side="left")

        current_ram = int(self.config_mgr.get("ram_gb", 4))
        self.ram_value_label = ctk.CTkLabel(
            ram_header,
            text=f"{current_ram} GB",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=ACCENT_GREEN,
        )
        self.ram_value_label.pack(side="right")

        self.ram_slider = ctk.CTkSlider(
            ram_card,
            from_=1,
            to=16,
            number_of_steps=15,
            progress_color=ACCENT_GREEN,
            command=self._on_ram_slider_change,
        )
        self.ram_slider.set(min(16, max(1, current_ram)))
        self.ram_slider.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 18))

        # --- Karta Java ---
        java_card = ctk.CTkFrame(
            frame,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        java_card.grid(row=3, column=0, sticky="ew", pady=(0, 12))
        java_card.grid_columnconfigure(0, weight=1)

        self.java_title_label = ctk.CTkLabel(
            java_card,
            text=self._t("settings_java_label"),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.java_title_label.grid(row=0, column=0, columnspan=3, sticky="w", padx=20, pady=(16, 8))

        self.java_entry = ctk.CTkEntry(
            java_card,
            height=36,
            fg_color=BG_INPUT,
            border_color=BORDER_SUBTLE,
            placeholder_text=self._t("settings_java_placeholder"),
        )
        self.java_entry.insert(0, str(self.config_mgr.get("java_path", "")))
        self.java_entry.grid(row=1, column=0, sticky="ew", padx=(20, 8), pady=(0, 10))
        self.java_entry.bind("<FocusOut>", lambda _e: self._save_java_entry())

        self.java_browse_btn = ctk.CTkButton(
            java_card,
            text=self._t("btn_browse"),
            width=100,
            height=36,
            fg_color="#2B303C",
            hover_color="#3A4150",
            command=self._browse_java,
        )
        self.java_browse_btn.grid(row=1, column=1, padx=(0, 8), pady=(0, 10))

        self.java_detect_btn = ctk.CTkButton(
            java_card,
            text=self._t("btn_detect"),
            width=90,
            height=36,
            fg_color=ACCENT_BLUE,
            hover_color=ACCENT_BLUE_HOVER,
            command=self._autodetect_java,
        )
        self.java_detect_btn.grid(row=1, column=2, padx=(0, 20), pady=(0, 10))

        self.java_hint_label = ctk.CTkLabel(
            java_card,
            text=self._t("settings_java_hint"),
            font=ctk.CTkFont(size=11),
            text_color=TEXT_MUTED,
        )
        self.java_hint_label.grid(row=2, column=0, columnspan=3, sticky="w", padx=20, pady=(0, 16))

        # --- Karta katalogu gry i pobierania ---
        dir_card = ctk.CTkFrame(
            frame,
            fg_color=BG_CARD,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        dir_card.grid(row=4, column=0, sticky="ew", pady=(0, 12))
        dir_card.grid_columnconfigure(0, weight=1)

        self.instances_title_label = ctk.CTkLabel(
            dir_card,
            text=self._t("settings_instances_label"),
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.instances_title_label.grid(row=0, column=0, sticky="w", padx=20, pady=(16, 6))

        dir_row = ctk.CTkFrame(dir_card, fg_color="transparent")
        dir_row.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 14))
        dir_row.grid_columnconfigure(0, weight=1)

        self.instances_label = ctk.CTkLabel(
            dir_row,
            text=str(self.config_mgr.instances_dir),
            font=ctk.CTkFont(family="Consolas", size=12),
            text_color=TEXT_MUTED,
            anchor="w",
        )
        self.instances_label.grid(row=0, column=0, sticky="ew")

        self.settings_open_folder_btn = ctk.CTkButton(
            dir_row,
            text=self._t("btn_open_game_folder"),
            width=150,
            height=34,
            fg_color="#2B303C",
            hover_color="#3A4150",
            command=self._open_game_folder,
        )
        self.settings_open_folder_btn.grid(row=0, column=1, padx=(10, 0))

        threads_header = ctk.CTkFrame(dir_card, fg_color="transparent")
        threads_header.grid(row=2, column=0, sticky="ew", padx=20, pady=(6, 4))
        self.threads_title_label = ctk.CTkLabel(
            threads_header,
            text=self._t("settings_threads_label"),
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.threads_title_label.pack(side="left")

        curr_threads = int(self.config_mgr.get("download_threads", 12))
        self.threads_label = ctk.CTkLabel(
            threads_header,
            text=str(curr_threads),
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=ACCENT_BLUE,
        )
        self.threads_label.pack(side="right")

        self.threads_slider = ctk.CTkSlider(
            dir_card,
            from_=4,
            to=16,
            number_of_steps=12,
            progress_color=ACCENT_BLUE,
            command=self._on_threads_slider_change,
        )
        self.threads_slider.set(min(16, max(4, curr_threads)))
        self.threads_slider.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 18))

        self.settings_saved_label = ctk.CTkLabel(
            frame,
            text=self._t("settings_autosave_hint"),
            font=ctk.CTkFont(size=12),
            text_color=TEXT_DIM,
        )
        self.settings_saved_label.grid(row=5, column=0, sticky="w", pady=(4, 0))

        return frame

    def _build_console_view(self) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self.content_area, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1)
        frame.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(frame, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self.console_title_label = ctk.CTkLabel(
            header,
            text=self._t("console_title"),
            font=ctk.CTkFont(size=24, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.console_title_label.pack(side="left")

        self.copy_logs_btn = ctk.CTkButton(
            header,
            text=self._t("btn_copy_logs"),
            width=100,
            height=32,
            fg_color="#2B303C",
            hover_color="#3A4150",
            command=self._copy_logs,
        )
        self.copy_logs_btn.pack(side="right", padx=(8, 0))

        self.clear_logs_btn = ctk.CTkButton(
            header,
            text=self._t("btn_clear"),
            width=90,
            height=32,
            fg_color="#2B303C",
            hover_color="#3A4150",
            command=self._clear_logs,
        )
        self.clear_logs_btn.pack(side="right")

        self.console_box = ctk.CTkTextbox(
            frame,
            font=ctk.CTkFont(family="Consolas", size=12),
            fg_color=BG_INPUT,
            text_color="#E5E7EB",
            border_width=1,
            border_color=BORDER_SUBTLE,
            wrap="word",
            state="disabled",
        )
        self.console_box.grid(row=1, column=0, sticky="nsew")

        return frame

    # ------------------------------------------------------------------
    # Nawigacja i logowanie
    # ------------------------------------------------------------------

    def _show_view(self, key: str) -> None:
        self._current_view = key
        for name, view in self.views.items():
            if name == key:
                view.grid(row=0, column=0, sticky="nsew")
            else:
                view.grid_forget()

        for name, btn in self.nav_buttons.items():
            if name == key:
                btn.configure(fg_color="#252A36", text_color=TEXT_PRIMARY)
            else:
                btn.configure(fg_color="transparent", text_color=TEXT_MUTED)

    def _append_log(self, message: str) -> None:
        def _write() -> None:
            # Pełna konsola (limit MAX_CONSOLE_LINES dla stabilnego zużycia RAM)
            self.console_box.configure(state="normal")
            self.console_box.insert("end", message + "\n")
            self._console_line_count += 1
            if self._console_line_count > MAX_CONSOLE_LINES:
                excess = self._console_line_count - MAX_CONSOLE_LINES
                self.console_box.delete("1.0", f"{excess + 1}.0")
                self._console_line_count = MAX_CONSOLE_LINES
            self.console_box.see("end")
            self.console_box.configure(state="disabled")

            # Podgląd na ekranie głównym (limit MAX_MINI_LOG_LINES)
            self.mini_log_box.configure(state="normal")
            self.mini_log_box.insert("end", message + "\n")
            self._mini_log_line_count += 1
            if self._mini_log_line_count > MAX_MINI_LOG_LINES:
                excess = self._mini_log_line_count - MAX_MINI_LOG_LINES
                self.mini_log_box.delete("1.0", f"{excess + 1}.0")
                self._mini_log_line_count = MAX_MINI_LOG_LINES
            self.mini_log_box.see("end")
            self.mini_log_box.configure(state="disabled")

        self.after(0, _write)

    def _clear_logs(self) -> None:
        for box in (self.console_box, self.mini_log_box):
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.configure(state="disabled")
        self._console_line_count = 0
        self._mini_log_line_count = 0

    def _copy_logs(self) -> None:
        text = self.console_box.get("1.0", "end").strip()
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
            self._set_status(self._t("status_copied_logs"))

    def _set_status(self, text: str, progress: Optional[float] = None) -> None:
        def _update() -> None:
            self.status_label.configure(text=text)
            if progress is not None:
                self.progress_bar.set(max(0.0, min(1.0, progress)))

        self.after(0, _update)

    # ------------------------------------------------------------------
    # Obsługa konta Microsoft i offline (non-premium)
    # ------------------------------------------------------------------

    def _refresh_account_ui(self) -> None:
        session = self.auth_mgr.session
        if session:
            self.account_name_label.configure(text=session.username)
            short_uuid = session.uuid[:8] + "..." if len(session.uuid) > 8 else session.uuid
            if session.is_offline:
                self.account_card_title.configure(text=self._t("account_header_offline"))
                self.account_sub_label.configure(text=self._t("account_sub_offline", uuid=short_uuid))
            else:
                self.account_card_title.configure(text=self._t("account_header_ms"))
                self.account_sub_label.configure(text=self._t("account_sub_premium", uuid=short_uuid))
            self.account_action_btn.configure(
                text=self._t("account_btn_logout"),
                fg_color="#2B303C",
                hover_color="#3A4150",
            )
            self.account_action_btn.pack_configure(pady=(0, 12))
            self.offline_login_btn.pack_forget()
        else:
            self.account_card_title.configure(text=self._t("account_header_none"))
            self.account_name_label.configure(text=self._t("account_logged_out"))
            self.account_sub_label.configure(text=self._t("account_login_prompt"))
            self.account_action_btn.configure(
                text=self._t("account_btn_ms"),
                fg_color=ACCENT_BLUE,
                hover_color=ACCENT_BLUE_HOVER,
            )
            self.account_action_btn.pack_configure(pady=(0, 6))
            self.offline_login_btn.configure(text=self._t("account_btn_offline"))
            self.offline_login_btn.pack(fill="x", padx=12, pady=(0, 12))

    def _open_offline_login(self) -> None:
        def _submit(nick: str) -> Optional[str]:
            try:
                session = self.auth_mgr.login_offline(nick)
            except AuthError as exc:
                return str(exc)
            self._refresh_account_ui()
            self._append_log(f"[Auth] Offline: {session.username} (UUID: {session.uuid})")
            self._set_status(self._t("status_logged_in_offline", nick=session.username))
            return None

        OfflineLoginDialog(self, _submit, lang=self.lang)

    def _on_account_button(self) -> None:
        if self.auth_mgr.is_logged_in():
            self.auth_mgr.logout()
            self._refresh_account_ui()
            self._append_log("[Auth] Signed out.")
            self._set_status(self._t("status_logged_out"))
            return

        self._start_microsoft_login()

    def _start_microsoft_login(self) -> None:
        if self._auth_cancel_event and not self._auth_cancel_event.is_set():
            return

        cancel_event = threading.Event()
        self._auth_cancel_event = cancel_event
        self.account_action_btn.configure(state="disabled", text=self._t("account_btn_connecting"))

        def _on_code(code: DeviceCodeResponse) -> None:
            def _open_dialog() -> None:
                self._device_dialog = DeviceCodeDialog(self, code, cancel_event, lang=self.lang)

            self.after(0, _open_dialog)

        def _status(msg: str) -> None:
            self._set_status(msg)
            self._append_log(f"[Auth] {msg}")
            self.after(0, lambda m=msg: self._device_dialog.set_status(m) if self._device_dialog else None)

        def _worker() -> None:
            try:
                session = self.auth_mgr.login_with_device_code(
                    on_code=_on_code,
                    cancel_event=cancel_event,
                    status_callback=_status,
                )
                self._append_log(f"[Auth] Signed in as: {session.username}")
                self._set_status(self._t("status_logged_in_ms", nick=session.username))
                self.after(0, self._finish_login_success)
            except AuthError as exc:
                self._append_log(f"[Auth] Error: {exc}")
                self._set_status(self._t("status_login_failed"))
                self.after(0, lambda e=str(exc): self._finish_login_error(e))
            except Exception as exc:
                self._append_log(f"[Auth] Unexpected error: {exc}")
                self.after(0, lambda e=str(exc): self._finish_login_error(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _finish_login_success(self) -> None:
        if self._device_dialog and self._device_dialog.winfo_exists():
            self._device_dialog.destroy()
        self._device_dialog = None
        self._auth_cancel_event = None
        self.account_action_btn.configure(state="normal")
        self._refresh_account_ui()

    def _finish_login_error(self, message: str) -> None:
        if self._device_dialog and self._device_dialog.winfo_exists():
            self._device_dialog.destroy()
        self._device_dialog = None
        self._auth_cancel_event = None
        self.account_action_btn.configure(state="normal")
        self._refresh_account_ui()
        if "anulowane" not in message.lower() and "cancelled" not in message.lower():
            messagebox.showerror(self._t("msg_ms_error_title"), message, parent=self)

    # ------------------------------------------------------------------
    # Lista wersji
    # ------------------------------------------------------------------

    def _load_versions_async(self) -> None:
        self.refresh_versions_btn.configure(state="disabled")
        self._set_status(self._t("status_loading_versions"))

        def _worker() -> None:
            try:
                manifest = self.downloader.fetch_version_manifest()
                self._manifest = manifest
                self.after(0, self._populate_versions_combo)
                self._set_status(self._t("status_versions_updated"))
            except DownloadError as exc:
                self._append_log(f"[Downloader] {exc}")
                self._set_status(self._t("status_versions_error"))
                self.after(0, lambda: self.version_combo.configure(values=[self._t("version_no_conn")]))
            finally:
                self.after(0, lambda: self.refresh_versions_btn.configure(state="normal"))

        threading.Thread(target=_worker, daemon=True).start()

    def _populate_versions_combo(self) -> None:
        if not self._manifest:
            return
        include_snaps = bool(self.snapshot_var.get())
        filtered = self.downloader.filter_versions(self._manifest, include_snapshots=include_snaps)
        self._versions_by_id = {v["id"]: v for v in filtered}
        ids = [v["id"] for v in filtered]
        if not ids:
            self.version_combo.configure(values=[self._t("version_empty")])
            return

        self.version_combo.configure(values=ids)
        saved_ver = str(self.config_mgr.get("selected_version", ""))
        if saved_ver in self._versions_by_id:
            self.version_combo.set(saved_ver)
        else:
            latest = (self._manifest.get("latest") or {}).get("release")
            default_ver = latest if latest in self._versions_by_id else ids[0]
            self.version_combo.set(default_ver)
            self.config_mgr.set("selected_version", default_ver)

    def _on_version_selected(self, version_id: str) -> None:
        if version_id in self._versions_by_id:
            self.config_mgr.set("selected_version", version_id)

    def _on_toggle_snapshots(self) -> None:
        self.config_mgr.set("show_snapshots", bool(self.snapshot_var.get()))
        self._populate_versions_combo()

    # ------------------------------------------------------------------
    # Ustawienia
    # ------------------------------------------------------------------

    def _on_ram_slider_change(self, value: float) -> None:
        ram = int(round(value))
        self.ram_value_label.configure(text=f"{ram} GB")
        self.quick_info_label.configure(text=f"RAM: {ram} GB")
        self.config_mgr.set("ram_gb", ram)

    def _on_threads_slider_change(self, value: float) -> None:
        threads = int(round(value))
        self.threads_label.configure(text=str(threads))
        self.config_mgr.set("download_threads", threads)
        self.downloader.max_workers = threads

    def _save_java_entry(self) -> None:
        path = self.java_entry.get().strip()
        self.config_mgr.set("java_path", path)

    def _browse_java(self) -> None:
        if os.name == "nt":
            filetypes = [("Java executable", "javaw.exe java.exe"), ("All files", "*.*")]
        else:
            filetypes = [("All files", "*")]
        selected = filedialog.askopenfilename(
            title=self._t("settings_java_label"),
            filetypes=filetypes,
        )
        if selected:
            self.java_entry.delete(0, "end")
            self.java_entry.insert(0, selected)
            self.config_mgr.set("java_path", selected)
            self._append_log(f"[Config] Java path: {selected}")

    def _autodetect_java(self) -> None:
        installs = find_all_java_installations()
        if not installs:
            messagebox.showwarning(
                self._t("msg_java_not_found_title"),
                self._t("msg_java_not_found_body"),
                parent=self,
            )
            return

        chosen = installs[0]
        self.java_entry.delete(0, "end")
        self.java_entry.insert(0, chosen)
        self.config_mgr.set("java_path", chosen)
        self._append_log(f"[Config] Detected {len(installs)} Java install(s). Selected: {chosen}")
        messagebox.showinfo(
            self._t("msg_java_found_title"),
            self._t("msg_java_found_body", path=chosen, count=len(installs)),
            parent=self,
        )

    def _open_game_folder(self) -> None:
        selected_ver = self.version_combo.get()
        if selected_ver in self._versions_by_id:
            target = self.config_mgr.get_instance_dir(selected_ver)
        else:
            target = self.config_mgr.instances_dir

        try:
            if os.name == "nt":
                os.startfile(str(target))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except OSError as exc:
            messagebox.showerror(self._t("msg_error_title"), str(exc), parent=self)

    # ------------------------------------------------------------------
    # Pobieranie i uruchamianie gry
    # ------------------------------------------------------------------

    def _set_busy_ui(
        self,
        busy: bool,
        button_text: Optional[str] = None,
        show_cancel: bool = False,
        cancel_text: Optional[str] = None,
    ) -> None:
        self._is_busy = busy
        self.play_btn.configure(
            state="disabled" if busy else "normal",
            text=button_text or self._t("btn_play"),
        )
        self.version_combo.configure(state="disabled" if busy else "normal")
        self.snapshot_switch.configure(state="disabled" if busy else "normal")
        if show_cancel:
            self.cancel_btn.configure(text=cancel_text or self._t("btn_cancel"))
            self.cancel_btn.grid(row=0, column=1, padx=(10, 0))
        else:
            self.cancel_btn.grid_forget()

    def _on_cancel_clicked(self) -> None:
        if self.runner.is_running():
            self._append_log("[Launcher] Terminating game process...")
            self.runner.terminate()
        elif self._download_cancel_event:
            self._download_cancel_event.set()
            self._set_status(self._t("status_cancelling"))

    def _on_play_clicked(self) -> None:
        if self._is_busy or self.runner.is_running():
            return

        if not self.auth_mgr.is_logged_in():
            messagebox.showwarning(
                self._t("msg_login_required_title"),
                self._t("msg_login_required_body"),
                parent=self,
            )
            return

        version_id = self.version_combo.get()
        version_entry = self._versions_by_id.get(version_id)
        if not version_entry:
            messagebox.showwarning(
                self._t("msg_no_version_title"),
                self._t("msg_no_version_body"),
                parent=self,
            )
            return

        java_path = self.java_entry.get().strip() or str(self.config_mgr.get("java_path", ""))
        self.config_mgr.set("java_path", java_path)
        if not java_path or not os.path.isfile(java_path):
            messagebox.showerror(
                self._t("msg_no_java_title"),
                self._t("msg_no_java_body"),
                parent=self,
            )
            return

        ram_gb = int(self.config_mgr.get("ram_gb", 4))
        self._download_cancel_event = threading.Event()
        self._set_busy_ui(
            True,
            button_text=self._t("btn_preparing"),
            show_cancel=True,
            cancel_text=self._t("btn_cancel"),
        )
        self._set_status(self._t("status_preparing", version=version_id), progress=0.0)
        self._append_log(f"[Launcher] === Launch {version_id} ===")

        def _worker() -> None:
            try:
                session = self.auth_mgr.ensure_valid_session(
                    status_callback=lambda msg: self._set_status(msg)
                )

                prepared = self.downloader.prepare_version(
                    version_entry=version_entry,
                    progress_cb=lambda frac, msg: self._set_status(msg, progress=frac),
                    cancel_event=self._download_cancel_event,
                )

                self._set_status(self._t("status_launching", version=version_id), progress=1.0)
                self.after(
                    0,
                    lambda: self._set_busy_ui(
                        True,
                        button_text=self._t("btn_running"),
                        show_cancel=True,
                        cancel_text=self._t("btn_stop"),
                    ),
                )

                self.runner.launch(
                    java_path=java_path,
                    ram_gb=ram_gb,
                    session=session,
                    prepared=prepared,
                    libraries_dir=self.config_mgr.libraries_dir,
                    launcher_name=str(self.config_mgr.get("launcher_name", "Endstone Launcher")),
                    launcher_version=str(self.config_mgr.get("launcher_version", "1.0.0")),
                    log_cb=self._append_log,
                    exit_cb=self._on_game_exit,
                )
            except (AuthError, DownloadError, LaunchError) as exc:
                self._append_log(f"[Error] {exc}")
                self._set_status(self._t("status_error_console"), progress=0.0)
                self.after(0, lambda e=str(exc): self._reset_after_error(e))
            except Exception as exc:
                self._append_log(f"[Critical] {exc}")
                self._set_status(self._t("status_unexpected_error"), progress=0.0)
                self.after(0, lambda e=str(exc): self._reset_after_error(e))

        threading.Thread(target=_worker, daemon=True).start()

    def _reset_after_error(self, message: str) -> None:
        self._set_busy_ui(False, button_text=self._t("btn_play"), show_cancel=False)
        if "anulowane" not in message.lower() and "cancelled" not in message.lower():
            messagebox.showerror(self._t("msg_launch_error_title"), message, parent=self)

    def _on_game_exit(self, exit_code: int) -> None:
        def _reset() -> None:
            self._set_busy_ui(False, button_text=self._t("btn_play"), show_cancel=False)
            if exit_code == 0:
                self._set_status(self._t("status_game_closed"), progress=0.0)
            else:
                self._set_status(self._t("status_game_crashed", code=exit_code), progress=0.0)

        self.after(0, _reset)

    def _on_close(self) -> None:
        if self._download_cancel_event:
            self._download_cancel_event.set()
        if self._auth_cancel_event:
            self._auth_cancel_event.set()
        self.destroy()

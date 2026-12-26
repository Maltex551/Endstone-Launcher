"""
Moduł zarządzania konfiguracją launchera.
Odpowiada za zapisywanie i wczytywanie ustawień użytkownika do pliku config.json
oraz automatyczne wykrywanie instalacji Javy w systemie Windows.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List


def _get_base_dir() -> Path:
    """
    Zwraca katalog bazowy aplikacji:
    - po skompilowaniu (PyInstaller --onefile): folder obok pliku .exe / AppImage,
    - w trybie skryptu Python: folder zawierający config.py.
    Zapewnia to trwały zapis config.json, session.json i plików gry bez uprawnień admina.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


# Katalog główny projektu
BASE_DIR: Path = _get_base_dir()
CONFIG_FILE: Path = BASE_DIR / "config.json"
DEFAULT_INSTANCES_DIR: Path = BASE_DIR / "instances"
DEFAULT_LIBRARIES_DIR: Path = BASE_DIR / "libraries"
DEFAULT_ASSETS_DIR: Path = BASE_DIR / "assets"
SESSION_FILE: Path = BASE_DIR / "session.json"


def _detect_default_java() -> str:
    """
    Próbuje automatycznie znaleźć plik wykonywalny Javy (javaw.exe lub java.exe)
    w systemie Windows poprzez zmienną PATH oraz polecenie `where`.
    """
    for candidate in ("javaw", "java"):
        found = shutil.which(candidate)
        if found:
            return found

    if os.name == "nt":
        for exe in ("javaw.exe", "java.exe"):
            try:
                result = subprocess.run(
                    ["where", exe],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                if result.returncode == 0:
                    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
                    if lines:
                        return lines[0]
            except (OSError, subprocess.SubprocessError):
                pass

    return ""


def find_all_java_installations() -> List[str]:
    """
    Zwraca listę wszystkich wykrytych ścieżek do plików javaw.exe / java.exe w systemie.
    """
    found: List[str] = []
    seen = set()

    def _add(path_str: str) -> None:
        norm = os.path.normcase(os.path.normpath(path_str))
        if norm not in seen and os.path.isfile(path_str):
            seen.add(norm)
            found.append(path_str)

    if os.name == "nt":
        for exe in ("javaw.exe", "java.exe"):
            try:
                result = subprocess.run(
                    ["where", exe],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                if result.returncode == 0:
                    for line in result.stdout.splitlines():
                        line = line.strip()
                        if line:
                            _add(line)
            except (OSError, subprocess.SubprocessError):
                pass

        # Przeszukaj typowe katalogi instalacyjne Javy na Windowsie
        search_roots = [
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
        ]
        vendor_dirs = (
            "Java",
            "Eclipse Adoptium",
            "AdoptOpenJDK",
            "Microsoft",
            "Zulu",
            "BellSoft",
            "Amazon Corretto",
        )
        for root in search_roots:
            if not root or not os.path.isdir(root):
                continue
            for vendor in vendor_dirs:
                vendor_path = Path(root) / vendor
                if not vendor_path.is_dir():
                    continue
                for exe in ("javaw.exe", "java.exe"):
                    for match in vendor_path.glob(f"*/bin/{exe}"):
                        _add(str(match))
    else:
        for exe in ("java", "javaw"):
            p = shutil.which(exe)
            if p:
                _add(p)

    return found


def get_default_config() -> Dict[str, Any]:
    """Zwraca słownik z domyślnymi ustawieniami launchera."""
    return {
        "java_path": _detect_default_java(),
        "ram_gb": 4,
        "selected_version": "",
        "show_snapshots": False,
        "instances_dir": str(DEFAULT_INSTANCES_DIR),
        "libraries_dir": str(DEFAULT_LIBRARIES_DIR),
        "assets_dir": str(DEFAULT_ASSETS_DIR),
        "launcher_name": "Endstone Launcher",
        "launcher_version": "1.0.0",
        "download_threads": 12,
        "close_on_launch": False,
        "language": "pl",
    }


class ConfigManager:
    """Klasa zarządzająca odczytem, walidacją i zapisem config.json."""

    def __init__(self, config_path: Path = CONFIG_FILE) -> None:
        self.config_path = Path(config_path)
        self.data: Dict[str, Any] = get_default_config()
        self.load()

    def load(self) -> Dict[str, Any]:
        """Wczytuje konfigurację z pliku config.json. W razie błędu używa wartości domyślnych."""
        defaults = get_default_config()
        if not self.config_path.exists():
            self.data = defaults
            self.save()
            return self.data

        try:
            with self.config_path.open("r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                merged = defaults.copy()
                merged.update(loaded)
                # Upewnij się, że ram_gb jest sensowną liczbą całkowitą
                try:
                    ram = int(merged.get("ram_gb", 4))
                    merged["ram_gb"] = max(1, min(64, ram))
                except (TypeError, ValueError):
                    merged["ram_gb"] = 4

                # Jeśli ścieżka do Javy jest pusta lub nie istnieje, spróbuj wykryć ponownie
                java_path = str(merged.get("java_path", "") or "")
                if not java_path or not os.path.isfile(java_path):
                    detected = _detect_default_java()
                    if detected:
                        merged["java_path"] = detected

                self.data = merged
            else:
                self.data = defaults
        except (OSError, json.JSONDecodeError):
            self.data = defaults

        return self.data

    def save(self) -> None:
        """Zapisuje aktualną konfigurację do pliku config.json."""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with self.config_path.open("w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, ensure_ascii=False)

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any, auto_save: bool = True) -> None:
        self.data[key] = value
        if auto_save:
            self.save()

    @property
    def instances_dir(self) -> Path:
        path = Path(self.data.get("instances_dir", DEFAULT_INSTANCES_DIR))
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def libraries_dir(self) -> Path:
        path = Path(self.data.get("libraries_dir", DEFAULT_LIBRARIES_DIR))
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def assets_dir(self) -> Path:
        path = Path(self.data.get("assets_dir", DEFAULT_ASSETS_DIR))
        path.mkdir(parents=True, exist_ok=True)
        return path

    def get_instance_dir(self, version_id: str) -> Path:
        path = self.instances_dir / version_id
        path.mkdir(parents=True, exist_ok=True)
        return path

"""
Moduł budowania komendy JVM i uruchamiania procesu Minecraft: Java Edition.
Obsługuje oba formaty argumentów z manifestu Mojang:
- stary format (`minecraftArguments`, np. 1.8.9, 1.12.2),
- nowy format (`arguments.jvm` i `arguments.game`, 1.13+), z oceną reguł `rules`
  i pomijaniem opcjonalnych flag (np. `--demo`, `--width`/`--height`).

Przechwytuje stdout i stderr procesu Javy w osobnym wątku i wysyła logi na żywo do GUI.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from auth import MinecraftSession
from downloader import evaluate_rules

LogCallback = Callable[[str], None]
ExitCallback = Callable[[int], None]


class LaunchError(Exception):
    """Wyjątek zgłaszany, gdy nie można zbudować lub uruchomić procesu gry."""


class MinecraftRunner:
    """Buduje komendę startową JVM i zarządza uruchomionym procesem gry."""

    def __init__(self) -> None:
        self.process: Optional[subprocess.Popen[str]] = None
        self._log_thread: Optional[threading.Thread] = None

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def terminate(self) -> None:
        """Zatrzymuje uruchomiony proces gry (jeśli działa)."""
        if self.process and self.process.poll() is None:
            try:
                self.process.terminate()
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Budowanie classpath i podmiana zmiennych ${...}
    # ------------------------------------------------------------------

    @staticmethod
    def build_classpath(classpath_jars: List[Path], client_jar: Path) -> str:
        """Łączy wszystkie biblioteki .jar i client.jar separatorem systemowym (';' na Windowsie)."""
        seen = set()
        entries: List[str] = []

        for jar in [*classpath_jars, client_jar]:
            resolved = str(jar.resolve())
            norm = os.path.normcase(resolved)
            if norm not in seen and jar.is_file():
                seen.add(norm)
                entries.append(resolved)

        return os.pathsep.join(entries)

    @staticmethod
    def _substitute_placeholders(value: str, placeholders: Dict[str, str]) -> str:
        result = value
        for key, replacement in placeholders.items():
            result = result.replace(f"${{{key}}}", replacement)
        return result

    @classmethod
    def _expand_argument_entries(
        cls,
        entries: List[Any],
        placeholders: Dict[str, str],
        features: Dict[str, bool],
    ) -> List[str]:
        """Rozwija wpisy z `arguments.jvm` lub `arguments.game` z uwzględnieniem `rules`."""
        expanded: List[str] = []
        for entry in entries:
            if isinstance(entry, str):
                expanded.append(cls._substitute_placeholders(entry, placeholders))
            elif isinstance(entry, dict):
                if not evaluate_rules(entry.get("rules"), features=features):
                    continue
                val = entry.get("value")
                if isinstance(val, str):
                    expanded.append(cls._substitute_placeholders(val, placeholders))
                elif isinstance(val, list):
                    for item in val:
                        expanded.append(cls._substitute_placeholders(str(item), placeholders))
        return expanded

    @staticmethod
    def _strip_unused_flags(args: List[str]) -> List[str]:
        """Usuwa ewentualne nieużywane flagi typu `--demo` oraz puste pary flag."""
        cleaned: List[str] = []
        skip_next = False
        for i, arg in enumerate(args):
            if skip_next:
                skip_next = False
                continue
            if arg == "--demo":
                continue
            # Usuń niepodstawione zmienne opcjonalne (np. --xuid ${auth_xuid})
            if arg.startswith("--") and i + 1 < len(args) and args[i + 1].startswith("${") and args[i + 1].endswith("}"):
                skip_next = True
                continue
            if arg.startswith("${") and arg.endswith("}"):
                continue
            cleaned.append(arg)
        return cleaned

    def build_command(
        self,
        java_path: str,
        ram_gb: int,
        session: MinecraftSession,
        prepared: Dict[str, Any],
        libraries_dir: Path,
        launcher_name: str = "Endstone Launcher",
        launcher_version: str = "1.0.0",
    ) -> List[str]:
        """
        Składa kompletną listę argumentów dla subprocess.Popen().
        """
        if not java_path or not os.path.isfile(java_path):
            raise LaunchError(
                "Nie znaleziono pliku wykonywalnego Javy (javaw.exe / java.exe).\n"
                "Wybierz poprawną ścieżkę w ustawieniach launchera."
            )

        version_json: Dict[str, Any] = prepared["version_json"]
        version_id: str = prepared["version_id"]
        instance_dir: Path = prepared["instance_dir"]
        client_jar: Path = prepared["client_jar"]
        natives_dir: Path = prepared["natives_dir"]
        classpath_jars: List[Path] = prepared["classpath_jars"]
        assets_dir: Path = prepared["assets_dir"]
        asset_index_id: str = prepared["asset_index_id"]
        main_class: str = version_json.get("mainClass", "net.minecraft.client.main.Main")

        classpath = self.build_classpath(classpath_jars, client_jar)
        version_type = str(version_json.get("type", "release"))

        placeholders: Dict[str, str] = {
            "auth_player_name": session.username,
            "version_name": version_id,
            "game_directory": str(instance_dir.resolve()),
            "assets_root": str(assets_dir.resolve()),
            "game_assets": str(assets_dir.resolve()),
            "assets_index_name": str(asset_index_id),
            "auth_uuid": session.uuid,
            "auth_access_token": session.access_token,
            "auth_session": f"token:{session.access_token}:{session.uuid}",
            "user_type": "legacy" if session.is_offline else "msa",
            "user_properties": "{}",
            "version_type": version_type,
            "natives_directory": str(natives_dir.resolve()),
            "launcher_name": launcher_name,
            "launcher_version": launcher_version,
            "classpath": classpath,
            "classpath_separator": os.pathsep,
            "library_directory": str(libraries_dir.resolve()),
            "clientid": "",
            "auth_xuid": "",
        }

        features: Dict[str, bool] = {
            "is_demo_user": False,
            "has_custom_resolution": False,
            "has_quick_plays_support": False,
            "is_quick_play_singleplayer": False,
            "is_quick_play_multiplayer": False,
            "is_quick_play_realms": False,
        }

        ram_val = max(1, int(ram_gb))
        cmd: List[str] = [
            java_path,
            f"-Xmx{ram_val}G",
            f"-Xms{min(ram_val, 1)}G",
        ]

        arguments = version_json.get("arguments")
        if isinstance(arguments, dict):
            # Nowy format (Minecraft 1.13+)
            jvm_entries = arguments.get("jvm") or []
            jvm_args = self._expand_argument_entries(jvm_entries, placeholders, features)

            # Upewnij się, że -Djava.library.path i -cp są zawsze obecne
            has_lib_path = any(a.startswith("-Djava.library.path=") for a in jvm_args)
            if not has_lib_path:
                jvm_args.append(f"-Djava.library.path={natives_dir.resolve()}")

            has_cp = ("-cp" in jvm_args) or ("-classpath" in jvm_args)
            if not has_cp:
                jvm_args.extend(["-cp", classpath])

            game_entries = arguments.get("game") or []
            game_args = self._expand_argument_entries(game_entries, placeholders, features)
            game_args = self._strip_unused_flags(game_args)

            cmd.extend(jvm_args)
            cmd.append(main_class)
            cmd.extend(game_args)
        else:
            # Stary format (minecraftArguments, np. 1.8.9, 1.12.2)
            mc_args_str = version_json.get("minecraftArguments", "")
            raw_game_args = shlex.split(mc_args_str)
            game_args = [self._substitute_placeholders(a, placeholders) for a in raw_game_args]
            game_args = self._strip_unused_flags(game_args)

            cmd.extend([
                f"-Djava.library.path={natives_dir.resolve()}",
                "-cp",
                classpath,
                main_class,
            ])
            cmd.extend(game_args)

        return cmd

    # ------------------------------------------------------------------
    # Uruchamianie procesu i strumieniowanie logów
    # ------------------------------------------------------------------

    def launch(
        self,
        java_path: str,
        ram_gb: int,
        session: MinecraftSession,
        prepared: Dict[str, Any],
        libraries_dir: Path,
        launcher_name: str = "Endstone Launcher",
        launcher_version: str = "1.0.0",
        log_cb: Optional[LogCallback] = None,
        exit_cb: Optional[ExitCallback] = None,
    ) -> subprocess.Popen[str]:
        """Uruchamia Minecrafta i rozpoczyna wątek odczytujący stdout/stderr na żywo."""
        if self.is_running():
            raise LaunchError("Gra jest już uruchomiona.")

        cmd = self.build_command(
            java_path=java_path,
            ram_gb=ram_gb,
            session=session,
            prepared=prepared,
            libraries_dir=libraries_dir,
            launcher_name=launcher_name,
            launcher_version=launcher_version,
        )
        instance_dir: Path = prepared["instance_dir"]

        # Loguj informację startową (z ukryciem tokenu dostępu!)
        if log_cb:
            safe_cmd = [
                "<ACCESS_TOKEN>" if arg == session.access_token else arg
                for arg in cmd
            ]
            log_cb(f"[Launcher] Katalog gry: {instance_dir}")
            log_cb(f"[Launcher] Uruchamianie procesu: {safe_cmd[0]} (-Xmx{ram_gb}G, {prepared['version_id']})")

        creationflags = 0
        if os.name == "nt":
            # Ukryj dodatkowe okno konsoli cmd, gdy używamy java.exe / javaw.exe
            creationflags = subprocess.CREATE_NO_WINDOW

        try:
            self.process = subprocess.Popen(
                cmd,
                cwd=str(instance_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
        except OSError as exc:
            raise LaunchError(f"Nie udało się uruchomić procesu Javy: {exc}") from exc

        def _stream_logs(proc: subprocess.Popen[str]) -> None:
            try:
                if proc.stdout is not None:
                    for line in proc.stdout:
                        if log_cb:
                            log_cb(line.rstrip("\r\n"))
            finally:
                exit_code = proc.wait()
                if log_cb:
                    log_cb(f"[Launcher] Proces gry zakończył się z kodem: {exit_code}")
                if exit_cb:
                    exit_cb(exit_code)

        self._log_thread = threading.Thread(target=_stream_logs, args=(self.process,), daemon=True)
        self._log_thread.start()
        return self.process

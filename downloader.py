"""
Moduł pobierania i weryfikacji plików Minecraft: Java Edition.
Obsługuje:
- pobieranie manifestu wersji (version_manifest_v2.json),
- filtrowanie wersji (release / snapshot),
- pobieranie szczegółowego JSON wersji, client.jar, bibliotek, natives i assetów,
- weryfikację sum kontrolnych SHA-1 (pomija poprawne istniejące pliki),
- obsługę starego formatu natives (classifiers) i nowego (osobne wpisy w libraries),
- automatyczne wypakowywanie bibliotek natywnych (.dll) do folderu natives/,
- wielowątkowe pobieranie przez ThreadPoolExecutor z raportowaniem postępu do GUI.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

VERSION_MANIFEST_URL = "https://launchermeta.mojang.com/mc/game/version_manifest_v2.json"
RESOURCES_BASE_URL = "https://resources.download.minecraft.net"

ProgressCallback = Callable[[float, str], None]  # (postęp 0.0..1.0, tekst statusu)


class DownloadError(Exception):
    """Wyjątek zgłaszany przy błędach pobierania lub weryfikacji plików gry."""


@dataclass
class DownloadTask:
    """Pojedynczy plik do pobrania i zweryfikowania."""

    url: str
    dest: Path
    sha1: Optional[str] = None
    size: Optional[int] = None
    label: str = ""


# ----------------------------------------------------------------------
# Wykrywanie systemu i architektury + ewaluacja reguł `rules`
# ----------------------------------------------------------------------

@lru_cache(maxsize=1)
def get_os_name() -> str:
    """Zwraca nazwę systemu w formacie używanym przez manifesty Mojang."""
    if os.name == "nt":
        return "windows"
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return "osx"
    return "linux"


@lru_cache(maxsize=1)
def get_os_arch() -> str:
    """Zwraca 'x64', 'arm64' lub 'x86' na podstawie architektury systemu."""
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64", "x64"):
        return "x64"
    if machine in ("arm64", "aarch64"):
        return "arm64"
    return "x86"


@lru_cache(maxsize=1)
def get_arch_bits() -> str:
    """Zwraca '64' lub '32' (używane do podmiany ${arch} w starych natives)."""
    return "64" if platform.architecture()[0].startswith("64") else "32"


def rule_matches_os(os_rule: Dict[str, Any]) -> bool:
    """Sprawdza, czy sekcja `os` z reguły Mojang pasuje do bieżącego systemu."""
    current_os = get_os_name()
    current_arch = get_os_arch()
    current_ver = platform.version()

    req_name = os_rule.get("name")
    if req_name and req_name != current_os:
        return False

    req_arch = os_rule.get("arch")
    if req_arch:
        if req_arch == "x86" and current_arch != "x86":
            return False
        if req_arch in ("x64", "x86_64", "amd64") and current_arch != "x64":
            return False
        if req_arch in ("arm64", "aarch64") and current_arch != "arm64":
            return False

    req_ver = os_rule.get("version")
    if req_ver:
        try:
            if not re.search(req_ver, current_ver):
                return False
        except re.error:
            return False

    return True


def evaluate_rules(
    rules: Optional[List[Dict[str, Any]]],
    features: Optional[Dict[str, bool]] = None,
) -> bool:
    """
    Ewaluuje listę reguł `rules` z manifestu Mojang.
    - Brak reguł oznacza zgodę (True).
    - Domyślny stan przy obecności reguł to disallow (False), a kolejne pasujące reguły go nadpisują.
    - Jeśli podano `features`, sprawdzane są też flagi typu `is_demo_user`, `has_custom_resolution` itp.
    """
    if not rules:
        return True

    features = features or {}
    allowed = False

    for rule in rules:
        action = rule.get("action", "allow")
        matches = True

        if "os" in rule:
            if not rule_matches_os(rule["os"]):
                matches = False

        if matches and "features" in rule:
            for feat_name, feat_val in rule["features"].items():
                if bool(features.get(feat_name, False)) != bool(feat_val):
                    matches = False
                    break

        if matches:
            allowed = (action == "allow")

    return allowed


def _is_native_library_entry(lib: Dict[str, Any]) -> bool:
    """
    Rozpoznaje nowy format natywnych bibliotek (Minecraft 1.19+), w którym
    natywne jary są osobnymi wpisami w `libraries` z nazwą zawierającą `:natives-`.
    """
    name = lib.get("name", "")
    return ":natives-" in name


def _get_windows_native_classifier(lib: Dict[str, Any]) -> Optional[str]:
    """Zwraca klucz klasyfikatora natywnego dla Windowsa ze starego formatu `natives`."""
    natives = lib.get("natives")
    if not isinstance(natives, dict):
        return None
    classifier = natives.get(get_os_name())
    if not classifier:
        return None
    return classifier.replace("${arch}", get_arch_bits())


# ----------------------------------------------------------------------
# Pomocnicze funkcje kryptograficzne i sieciowe
# ----------------------------------------------------------------------

def compute_sha1(file_path: Path) -> str:
    """Oblicza sumę kontrolną SHA-1 pliku w kawałkach (małe zużycie RAM)."""
    sha1 = hashlib.sha1()
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            sha1.update(chunk)
    return sha1.hexdigest().lower()


def verify_file(file_path: Path, expected_sha1: Optional[str] = None, expected_size: Optional[int] = None) -> bool:
    """Sprawdza, czy plik istnieje oraz czy zgadza się jego rozmiar i SHA-1."""
    if not file_path.is_file():
        return False
    try:
        if expected_size is not None and file_path.stat().st_size != expected_size:
            return False
        if expected_sha1:
            return compute_sha1(file_path) == expected_sha1.lower()
        return file_path.stat().st_size > 0
    except OSError:
        return False


class MinecraftDownloader:
    """Klasa odpowiedzialna za pobieranie i przygotowanie plików wybranej wersji gry."""

    def __init__(
        self,
        instances_dir: Path,
        libraries_dir: Path,
        assets_dir: Path,
        max_workers: int = 12,
        timeout: int = 30,
    ) -> None:
        self.instances_dir = Path(instances_dir)
        self.libraries_dir = Path(libraries_dir)
        self.assets_dir = Path(assets_dir)
        self.max_workers = max(1, min(32, int(max_workers)))
        self.timeout = timeout
        self._thread_local = threading.local()

    def _get_session(self) -> requests.Session:
        """Zwraca osobną sesję HTTP dla każdego wątku (bezpieczne dla ThreadPoolExecutor)."""
        session = getattr(self._thread_local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update({"User-Agent": "EndstoneLauncher/1.0"})
            self._thread_local.session = session
        return session

    # ------------------------------------------------------------------
    # Manifest wersji
    # ------------------------------------------------------------------

    def fetch_version_manifest(self) -> Dict[str, Any]:
        """Pobiera version_manifest_v2.json z serwerów Mojang."""
        try:
            resp = self._get_session().get(VERSION_MANIFEST_URL, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as exc:
            raise DownloadError(f"Nie udało się pobrać listy wersji (brak internetu?): {exc}") from exc
        except ValueError as exc:
            raise DownloadError(f"Otrzymano niepoprawny manifest wersji JSON: {exc}") from exc

    @staticmethod
    def filter_versions(manifest: Dict[str, Any], include_snapshots: bool = False) -> List[Dict[str, Any]]:
        """Filtruje listę wersji do release (lub release + snapshot)."""
        allowed_types = {"release", "snapshot"} if include_snapshots else {"release"}
        return [
            v for v in manifest.get("versions", [])
            if v.get("type") in allowed_types
        ]

    def fetch_version_json(
        self,
        version_entry: Dict[str, Any],
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """
        Pobiera (lub wczytuje z cache) szczegółowy plik JSON wybranej wersji
        i zapisuje go w `instances/<wersja>/<wersja>.json`.
        """
        version_id = version_entry["id"]
        instance_dir = self.instances_dir / version_id
        instance_dir.mkdir(parents=True, exist_ok=True)
        version_json_path = instance_dir / f"{version_id}.json"

        expected_sha1 = version_entry.get("sha1")
        if not force_refresh and verify_file(version_json_path, expected_sha1=expected_sha1):
            try:
                with version_json_path.open("r", encoding="utf-8") as fh:
                    return json.load(fh)
            except (OSError, json.JSONDecodeError):
                pass

        url = version_entry.get("url")
        if not url:
            raise DownloadError(f"Brak adresu URL manifestu dla wersji {version_id}.")

        try:
            resp = self._get_session().get(url, timeout=self.timeout)
            resp.raise_for_status()
            content = resp.content
        except requests.RequestException as exc:
            # Jeśli nie ma sieci, a plik lokalny istnieje — spróbuj go użyć
            if version_json_path.is_file():
                try:
                    with version_json_path.open("r", encoding="utf-8") as fh:
                        return json.load(fh)
                except (OSError, json.JSONDecodeError):
                    pass
            raise DownloadError(f"Nie udało się pobrać pliku JSON wersji {version_id}: {exc}") from exc

        if expected_sha1:
            actual = hashlib.sha1(content).hexdigest().lower()
            if actual != expected_sha1.lower():
                raise DownloadError(
                    f"Błędna suma SHA-1 pliku {version_id}.json (oczekiwano {expected_sha1}, otrzymano {actual})."
                )

        version_json_path.write_bytes(content)
        return json.loads(content.decode("utf-8"))

    # ------------------------------------------------------------------
    # Pobieranie pojedynczego pliku z weryfikacją SHA-1 i ponowieniem
    # ------------------------------------------------------------------

    def _download_single(self, task: DownloadTask, retries: int = 3) -> bool:
        """
        Pobiera pojedynczy plik z ponawianiem i weryfikacją SHA-1.
        Zwraca True, jeśli plik został pobrany, lub False, jeśli już istniał z poprawnym hashem.
        """
        if verify_file(task.dest, expected_sha1=task.sha1, expected_size=task.size):
            return False

        task.dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = task.dest.with_suffix(task.dest.suffix + ".tmp")

        last_error: Optional[Exception] = None
        for attempt in range(1, retries + 1):
            try:
                session = self._get_session()
                with session.get(task.url, stream=True, timeout=self.timeout) as resp:
                    resp.raise_for_status()
                    sha1 = hashlib.sha1()
                    with tmp_path.open("wb") as fh:
                        for chunk in resp.iter_content(chunk_size=65536):
                            if chunk:
                                fh.write(chunk)
                                sha1.update(chunk)

                if task.sha1:
                    digest = sha1.hexdigest().lower()
                    if digest != task.sha1.lower():
                        tmp_path.unlink(missing_ok=True)
                        raise DownloadError(
                            f"Błędna suma SHA-1 dla {task.dest.name}: "
                            f"oczekiwano {task.sha1}, otrzymano {digest}"
                        )

                tmp_path.replace(task.dest)
                return True
            except Exception as exc:
                last_error = exc
                tmp_path.unlink(missing_ok=True)
                if attempt == retries:
                    break

        raise DownloadError(f"Nie udało się pobrać {task.dest.name} ({task.url}): {last_error}")

    def _run_tasks(
        self,
        tasks: List[DownloadTask],
        progress_cb: Optional[ProgressCallback],
        base_progress: float,
        weight: float,
        phase_label: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        """Wykonuje listę zadań pobierania wielowątkowo."""
        if not tasks:
            if progress_cb:
                progress_cb(base_progress + weight, f"{phase_label}: wszystko aktualne.")
            return

        total = len(tasks)
        completed = 0
        downloaded = 0
        lock = threading.Lock()

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {executor.submit(self._download_single, task): task for task in tasks}
            try:
                for future in as_completed(futures):
                    if cancel_event and cancel_event.is_set():
                        for f in futures:
                            f.cancel()
                        raise DownloadError("Pobieranie zostało anulowane przez użytkownika.")

                    was_downloaded = future.result()
                    with lock:
                        completed += 1
                        if was_downloaded:
                            downloaded += 1
                        if progress_cb and (completed % 5 == 0 or completed == total):
                            frac = base_progress + (completed / total) * weight
                            progress_cb(
                                frac,
                                f"{phase_label}: {completed}/{total} (pobrano nowych: {downloaded})",
                            )
            except Exception:
                for f in futures:
                    f.cancel()
                raise

    # ------------------------------------------------------------------
    # Parsowanie bibliotek i wypakowywanie natives (.dll)
    # ------------------------------------------------------------------

    def parse_libraries(self, version_json: Dict[str, Any]) -> Tuple[List[DownloadTask], List[Path], List[Tuple[Path, List[str]]]]:
        """
        Parsuje sekcję `libraries` pod bieżący system (Windows) i architekturę.
        Zwraca krotkę:
        - tasks: lista plików .jar do pobrania (zwykłe + natives),
        - classpath_jars: ścieżki do zwykłych bibliotek .jar (do classpath),
        - native_jars: lista (ścieżka_jar, lista_wzorców_exclude) do rozpakowania do natives/.
        """
        tasks: List[DownloadTask] = []
        classpath_jars: List[Path] = []
        native_jars: List[Tuple[Path, List[str]]] = []
        seen_dests = set()

        for lib in version_json.get("libraries", []):
            if not evaluate_rules(lib.get("rules")):
                continue

            downloads = lib.get("downloads", {}) or {}
            exclude_list = list((lib.get("extract") or {}).get("exclude") or [])

            # 1) Główny artefakt (zwykła biblioteka lub natywna w nowym formacie 1.19+)
            artifact = downloads.get("artifact")
            if artifact and artifact.get("url") and artifact.get("path"):
                dest = self.libraries_dir / Path(artifact["path"])
                if dest not in seen_dests:
                    seen_dests.add(dest)
                    tasks.append(
                        DownloadTask(
                            url=artifact["url"],
                            dest=dest,
                            sha1=artifact.get("sha1"),
                            size=artifact.get("size"),
                            label=dest.name,
                        )
                    )
                if _is_native_library_entry(lib):
                    native_jars.append((dest, exclude_list))
                else:
                    if dest not in classpath_jars:
                        classpath_jars.append(dest)

            # 2) Stary format natives w `downloads.classifiers` (np. 1.8.9, 1.12.2, 1.16.5)
            classifier_key = _get_windows_native_classifier(lib)
            classifiers = downloads.get("classifiers") or {}
            if classifier_key and classifier_key in classifiers:
                native_info = classifiers[classifier_key]
                if native_info.get("url") and native_info.get("path"):
                    dest = self.libraries_dir / Path(native_info["path"])
                    if dest not in seen_dests:
                        seen_dests.add(dest)
                        tasks.append(
                            DownloadTask(
                                url=native_info["url"],
                                dest=dest,
                                sha1=native_info.get("sha1"),
                                size=native_info.get("size"),
                                label=dest.name,
                            )
                        )
                    native_jars.append((dest, exclude_list))

        return tasks, classpath_jars, native_jars

    @staticmethod
    def extract_natives(native_jars: List[Tuple[Path, List[str]]], natives_dir: Path) -> int:
        """
        Wypakowuje pliki natywne (.dll na Windowsie, ewentualnie .so/.dylib na innych OS)
        z archiwów .jar do folderu `natives_dir`, pomijając `META-INF/` oraz reguły `exclude`.
        """
        natives_dir.mkdir(parents=True, exist_ok=True)
        extracted_count = 0

        if os.name == "nt":
            valid_exts = (".dll",)
        elif get_os_name() == "osx":
            valid_exts = (".dylib", ".jnilib")
        else:
            valid_exts = (".so",)

        for jar_path, excludes in native_jars:
            if not jar_path.is_file():
                continue
            try:
                with zipfile.ZipFile(jar_path, "r") as zf:
                    for member in zf.namelist():
                        if member.endswith("/"):
                            continue
                        if member.startswith("META-INF/"):
                            continue
                        if any(member.startswith(ex) for ex in excludes):
                            continue
                        if not member.lower().endswith(valid_exts):
                            continue

                        target_path = natives_dir / Path(member).name
                        target_info = zf.getinfo(member)
                        # Pomiń, jeśli plik już istnieje i ma ten sam rozmiar
                        if target_path.is_file() and target_path.stat().st_size == target_info.file_size:
                            continue

                        with zf.open(member) as src, target_path.open("wb") as dst:
                            dst.write(src.read())
                        extracted_count += 1
            except (zipfile.BadZipFile, OSError) as exc:
                raise DownloadError(f"Nie udało się rozpakować natywnej biblioteki {jar_path.name}: {exc}") from exc

        return extracted_count

    # ------------------------------------------------------------------
    # Główna metoda przygotowania całej wersji do uruchomienia
    # ------------------------------------------------------------------

    def prepare_version(
        self,
        version_entry: Dict[str, Any],
        progress_cb: Optional[ProgressCallback] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """
        Kompletny proces przygotowania wybranej wersji:
        1. Pobiera szczegółowy JSON wersji.
        2. Pobiera `client.jar` do `instances/<wersja>/`.
        3. Pobiera biblioteki `.jar` i archiwa `natives`.
        4. Wypakowuje pliki `.dll` do `instances/<wersja>/natives/`.
        5. Pobiera `assetIndex` oraz brakujące obiekty do `assets/objects/`.

        Zwraca słownik z metadanymi potrzebnymi dla `runner.py`.
        """
        version_id = version_entry["id"]
        instance_dir = self.instances_dir / version_id
        natives_dir = instance_dir / "natives"
        instance_dir.mkdir(parents=True, exist_ok=True)
        natives_dir.mkdir(parents=True, exist_ok=True)

        if progress_cb:
            progress_cb(0.02, f"Pobieranie manifestu wersji {version_id}...")
        version_json = self.fetch_version_json(version_entry)

        # 1) client.jar
        client_info = (version_json.get("downloads") or {}).get("client")
        if not client_info or not client_info.get("url"):
            raise DownloadError(f"Brak sekcji downloads.client w manifeście wersji {version_id}.")

        client_jar_path = instance_dir / "client.jar"
        client_task = DownloadTask(
            url=client_info["url"],
            dest=client_jar_path,
            sha1=client_info.get("sha1"),
            size=client_info.get("size"),
            label=f"client.jar ({version_id})",
        )
        if progress_cb:
            progress_cb(0.05, f"Sprawdzanie client.jar ({version_id})...")
        self._download_single(client_task)
        if progress_cb:
            progress_cb(0.12, f"client.jar gotowy.")

        if cancel_event and cancel_event.is_set():
            raise DownloadError("Pobieranie zostało anulowane przez użytkownika.")

        # 2) Biblioteki i natives
        if progress_cb:
            progress_cb(0.14, "Analizowanie bibliotek i natywnych modułów...")
        lib_tasks, classpath_jars, native_jars = self.parse_libraries(version_json)
        self._run_tasks(
            lib_tasks,
            progress_cb=progress_cb,
            base_progress=0.14,
            weight=0.34,
            phase_label="Biblioteki",
            cancel_event=cancel_event,
        )

        # 3) Rozpakowanie natives (.dll)
        if progress_cb:
            progress_cb(0.49, "Wypakowywanie bibliotek natywnych (.dll)...")
        self.extract_natives(native_jars, natives_dir)

        if cancel_event and cancel_event.is_set():
            raise DownloadError("Pobieranie zostało anulowane przez użytkownika.")

        # 4) assetIndex + asset objects
        asset_index_info = version_json.get("assetIndex") or {}
        asset_index_id = asset_index_info.get("id", version_json.get("assets", "legacy"))
        indexes_dir = self.assets_dir / "indexes"
        objects_dir = self.assets_dir / "objects"
        indexes_dir.mkdir(parents=True, exist_ok=True)
        objects_dir.mkdir(parents=True, exist_ok=True)

        asset_index_path = indexes_dir / f"{asset_index_id}.json"
        if asset_index_info.get("url"):
            if progress_cb:
                progress_cb(0.51, f"Pobieranie indeksu assetów ({asset_index_id})...")
            self._download_single(
                DownloadTask(
                    url=asset_index_info["url"],
                    dest=asset_index_path,
                    sha1=asset_index_info.get("sha1"),
                    size=asset_index_info.get("size"),
                    label=f"{asset_index_id}.json",
                )
            )

            try:
                with asset_index_path.open("r", encoding="utf-8") as fh:
                    asset_index_data = json.load(fh)
            except (OSError, json.JSONDecodeError) as exc:
                raise DownloadError(f"Nie udało się odczytać indeksu assetów {asset_index_id}: {exc}") from exc

            asset_tasks: List[DownloadTask] = []
            seen_hashes = set()
            for obj_name, obj_meta in (asset_index_data.get("objects") or {}).items():
                obj_hash = obj_meta.get("hash")
                if not obj_hash or obj_hash in seen_hashes:
                    continue
                seen_hashes.add(obj_hash)
                prefix = obj_hash[:2]
                dest = objects_dir / prefix / obj_hash
                size = obj_meta.get("size")
                # Szybka wstępna filtracja — jeśli rozmiar i SHA-1 już pasują, pomiń dodawanie
                if verify_file(dest, expected_sha1=obj_hash, expected_size=size):
                    continue
                url = f"{RESOURCES_BASE_URL}/{prefix}/{obj_hash}"
                asset_tasks.append(
                    DownloadTask(
                        url=url,
                        dest=dest,
                        sha1=obj_hash,
                        size=size,
                        label=obj_name,
                    )
                )

            self._run_tasks(
                asset_tasks,
                progress_cb=progress_cb,
                base_progress=0.52,
                weight=0.47,
                phase_label="Assety",
                cancel_event=cancel_event,
            )

        if progress_cb:
            progress_cb(1.0, f"Wersja {version_id} jest gotowa do uruchomienia.")

        return {
            "version_id": version_id,
            "version_json": version_json,
            "instance_dir": instance_dir,
            "client_jar": client_jar_path,
            "natives_dir": natives_dir,
            "classpath_jars": classpath_jars,
            "assets_dir": self.assets_dir,
            "asset_index_id": asset_index_id,
        }

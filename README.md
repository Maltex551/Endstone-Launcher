# Autorzy
- Maltex553
- Google Gemini (Antigravity)


# Endstone Launcher

Lekki, nowoczesny launcher do **Minecraft: Java Edition** napisany w Pythonie z ciemnym interfejsem **CustomTkinter**. Działa w trybie portable (bez instalacji i bez uprawnień administratora) i obsługuje zarówno oficjalne konta Microsoft, jak i konta offline (non-premium).

## Funkcje

- **Ciemne, czytelne GUI** (CustomTkinter) z panelem bocznym, wyborem wersji i konsolą logów na żywo.
- **Dwa języki (PL / EN)** — przełączane na żywo z panelu bocznego lub w ustawieniach (zapisywane w `config.json`).
- **Konta Microsoft (OAuth 2.0 Device Code Flow)** — pełny łańcuch: Microsoft → Xbox Live → XSTS → Minecraft Services → profil gracza, z zapisem sesji i automatycznym odświeżaniem tokenu.
- **Konta non-premium (Offline)** — logowanie własnym nickiem z deterministycznym UUID v3 (`OfflinePlayer:<nick>`).
- **Inteligentny downloader**:
  - pobiera listę wersji z `version_manifest_v2.json` (filtrowanie Release / Snapshot),
  - weryfikuje sumy kontrolne **SHA-1** (pomija poprawne pliki),
  - obsługuje stary (`classifiers`) i nowy format bibliotek natywnych (`natives-windows`) i wypakowuje `.dll` do `natives/`,
  - pobiera brakujące assety wielowątkowo (`ThreadPoolExecutor`).
- **Pełna zgodność wersji** — obsługuje zarówno stary format argumentów (`minecraftArguments`, np. 1.8.9 / 1.12.2), jak i nowy (`arguments.jvm` / `arguments.game`, 1.13+).
- **Automatyczne wykrywanie Javy** (`PATH`, `where`, popularne katalogi JDK) oraz suwak RAM (`-Xmx`).
- **Konsola logów z limitem bufora** — nie obciąża pamięci podczas długich sesji gry.

## Struktura projektu

```text
EndstoneLauncher/
├── main.py             # Punkt wejścia aplikacji
├── gui.py              # Interfejs graficzny CustomTkinter
├── i18n.py             # Tłumaczenia PL / EN
├── config.py           # Konfiguracja (config.json) i wykrywanie Javy
├── auth.py             # Logowanie Microsoft OAuth 2.0 i offline (non-premium)
├── downloader.py       # Pobieranie manifestów, bibliotek, natives i assetów
├── runner.py           # Budowanie komendy JVM i uruchamianie gry
├── requirements.txt    # Zależności Pythona
├── build_windows.bat   # Skrypt budujący EndstoneLauncher.exe
└── build_linux.sh      # Skrypt budujący EndstoneLauncher-x86_64.AppImage
```

## Wymagania systemowe

### Minimalne (sam launcher + starsze wersje MC, np. 1.8.9–1.16.5)
- **System:** Windows 7 SP1 / 8 / 8.1 (z plikiem `EndstoneLauncher-win7-x86.exe`), Windows 10/11 (64-bit lub 32-bit z `EndstoneLauncher-x86.exe`) lub Linux (64-bit)
- **Procesor:** 2-rdzeniowy CPU z obsługą SSE2
- **RAM:** 2 GB RAM (launcher zużywa ~80–150 MB; dla MC 32-bit maks. ~1–1.5 GB)
- **Dysk:** ~50 MB na launcher + min. 1 GB wolnego miejsca na pliki gry (biblioteki, assety, światy)
- **Java:**
  - MC **1.20.5+**: Java **21** (tylko 64-bit)
  - MC **1.18–1.20.4**: Java **17** (tylko 64-bit)
  - MC **1.8–1.16.5**: Java **8** (działa również na 32-bit)
- **Internet:** wymagany do pobrania listy wersji, plików gry oraz logowania Microsoft (tryb offline z pobranymi plikami działa bez sieci)

### Zalecane (nowoczesny Minecraft 1.20+)
- **System:** Windows 10/11 (64-bit) lub Linux (64-bit)
- **RAM:** 8 GB RAM (4 GB przydzielone dla gry)
- **Dysk:** 5+ GB wolnego miejsca (SSD)
- **Java:** 21 (64-bit)

## Uruchamianie z kodu źródłowego

Wymagania: **Python 3.10+** oraz zainstalowana odpowiednia wersja **Javy**.

```bash
pip install -r requirements.txt
python main.py
```

## Konfiguracja logowania Microsoft (opcjonalne)

Aby korzystać z oficjalnych kont Microsoft, zarejestruj darmową aplikację w [Microsoft Entra ID / Azure Portal](https://portal.azure.com/):

1. Przejdź do **Microsoft Entra ID → App registrations → New registration**.
2. Wybierz typ konta: **Accounts in any organizational directory and personal Microsoft accounts**.
3. W **Authentication → Advanced settings** ustaw **Allow public client flows = Yes** i zapisz.
4. Skopiuj **Application (client) ID** i wklej go do stałej `CLIENT_ID` w pliku `auth.py`.

Konta offline (non-premium) działają od razu, bez żadnej konfiguracji.

## Kompilacja (portable, bez Pythona i bez admina)

### Windows (`.exe`)
Uruchom:
```bat
build_windows.bat
```
Wynikowy plik pojawi się w: `dist\EndstoneLauncher.exe`.  
Wszystkie dane (`config.json`, `session.json`, `instances/`, `libraries/`, `assets/`) zapisywane są obok pliku `.exe`.

### Linux (`.AppImage`)
Na systemie Linux (lub w WSL) uruchom:
```bash
chmod +x build_linux.sh
./build_linux.sh

Skompiluje to caly kod to pliku .AppImage i nie trzeba bedzie uruchamiac go za pomocą pythona, Na czas instalacji musisz miec zainstalowanego pythona i w terminalu wpisac pip install -r requirements.txt 
```
Wynikowy plik pojawi się w: `dist/EndstoneLauncher-x86_64.AppImage`.


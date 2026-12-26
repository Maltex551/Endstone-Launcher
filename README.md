# Endstone-Launcher
Lightweight Minecraft launcher for Windows (7–11, x86/x64, no admin rights) and Linux (.AppImage via build script). Supports offline/non-premium play and optional Microsoft login. To first play read README.md

# Authors
- Maltex553
- Google Gemini (Antigravity)

# Endstone Launcher

A lightweight, modern launcher for **Minecraft: Java Edition** written in Python with a dark **CustomTkinter** interface. It runs in portable mode (no installation and no administrator privileges required) and supports both official Microsoft accounts and offline (non-premium) accounts.

## Features

- **Clean, dark GUI** (CustomTkinter) with a sidebar, version selector, and live log console.
- **Two languages (PL / EN)** — switchable on the fly from the sidebar or settings (saved in `config.json`).
- **Microsoft accounts (OAuth 2.0 Device Code Flow)** — full chain: Microsoft → Xbox Live → XSTS → Minecraft Services → player profile, with session persistence and automatic token refresh.
- **Non-premium (Offline) accounts** — sign in with a custom nickname using a deterministic UUID v3 (`OfflinePlayer:<nick>`).
- **Smart downloader**:
  - fetches the version list from `version_manifest_v2.json` (Release / Snapshot filtering),
  - verifies **SHA-1** checksums (skips valid files),
  - supports both legacy (`classifiers`) and modern native library formats (`natives-windows`) and extracts `.dll` files to `natives/`,
  - downloads missing assets concurrently (`ThreadPoolExecutor`).
- **Full version compatibility** — supports both legacy arguments (`minecraftArguments`, e.g., 1.8.9 / 1.12.2) and modern arguments (`arguments.jvm` / `arguments.game`, 1.13+).
- **Automatic Java detection** (`PATH`, `where`, common JDK directories) and a RAM slider (`-Xmx`).
- **Log console with a buffer limit** — avoids memory bloat during long play sessions.

## Project Structure

```text
EndstoneLauncher/
├── main.py             # Application entry point
├── gui.py              # CustomTkinter graphical interface
├── i18n.py             # PL / EN translations
├── config.py           # Configuration (config.json) and Java detection
├── auth.py             # Microsoft OAuth 2.0 and offline (non-premium) login
├── downloader.py       # Manifest, library, natives, and asset downloads
├── runner.py           # JVM command builder and game launcher
├── requirements.txt    # Python dependencies
├── build_windows.bat   # Build script for EndstoneLauncher.exe
└── build_linux.sh      # Build script for EndstoneLauncher-x86_64.AppImage

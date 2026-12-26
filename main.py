"""
Punkt wejścia dla launchera MyLauncher (Minecraft: Java Edition).
Uruchomienie:
    python main.py
"""

from __future__ import annotations

import sys


def main() -> int:
    try:
        from gui import MinecraftLauncherApp
    except ImportError as exc:
        print(
            f"Błąd importu zależności: {exc}\n"
            "Zainstaluj wymagane pakiety poleceniem:\n"
            "    pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 1

    app = MinecraftLauncherApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

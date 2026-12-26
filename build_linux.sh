#!/usr/bin/env bash
set -euo pipefail

APP_NAME="EndstoneLauncher"
APP_DISPLAY_NAME="Endstone Launcher"
APPDIR="build/${APP_NAME}.AppDir"

echo "=== 1. Instalacja zaleznosci ==="
python3 -m pip install --upgrade -r requirements.txt pyinstaller

echo "=== 2. Kompilacja binarki Linux (PyInstaller) ==="
python3 -m PyInstaller --noconfirm --clean --onefile --windowed \
    --name "${APP_NAME}" \
    --collect-all customtkinter \
    --hidden-import=PIL._tkinter_finder \
    --optimize 2 \
    main.py

echo "=== 3. Tworzenie struktury AppDir ==="
rm -rf "${APPDIR}"
mkdir -p "${APPDIR}/usr/bin"
cp "dist/${APP_NAME}" "${APPDIR}/usr/bin/${APP_NAME}"
chmod +x "${APPDIR}/usr/bin/${APP_NAME}"

cat > "${APPDIR}/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/EndstoneLauncher" "$@"
EOF
chmod +x "${APPDIR}/AppRun"

cat > "${APPDIR}/${APP_NAME}.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=${APP_DISPLAY_NAME}
Exec=${APP_NAME}
Icon=${APP_NAME}
Categories=Game;
Terminal=false
EOF

# Wygeneruj prosta ikone PNG 256x256 (jesli brak wlasnej icon.png)
if [ -f "icon.png" ]; then
    cp "icon.png" "${APPDIR}/${APP_NAME}.png"
else
    python3 -c "from PIL import Image, ImageDraw; img=Image.new('RGBA',(256,256),(30,34,43,255)); d=ImageDraw.Draw(img); d.rounded_rectangle([16,16,240,240],radius=40,fill=(46,158,79,255)); d.rectangle([64,72,192,184],fill=(17,19,24,255)); img.save('${APPDIR}/${APP_NAME}.png')"
fi

echo "=== 4. Pakowanie AppImage (appimagetool) ==="
if [ ! -x "./appimagetool-x86_64.AppImage" ]; then
    curl -fL "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage" -o appimagetool-x86_64.AppImage
    chmod +x appimagetool-x86_64.AppImage
fi

ARCH=x86_64 ./appimagetool-x86_64.AppImage "${APPDIR}" "dist/${APP_NAME}-x86_64.AppImage"
echo "Gotowe! Plik AppImage: dist/${APP_NAME}-x86_64.AppImage"

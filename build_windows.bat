@echo off
setlocal
echo === Budowanie EndstoneLauncher.exe (Windows, portable, bez instalacji) ===
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name "EndstoneLauncher" ^
    --collect-all customtkinter ^
    --hidden-import=PIL._tkinter_finder ^
    --optimize 2 ^
    main.py
echo.
echo Gotowe! Plik EXE znajduje sie w: dist\EndstoneLauncher.exe
endlocal

@echo off
REM Builds FPS_Overlay.exe from fps_overlay.py
REM Put this file and icon.ico in the same folder as fps_overlay.py, then double-click it.
REM Requires Python 3.8+ installed (tick "Add Python to PATH" in the installer).

python -m pip install --upgrade pyinstaller
if errorlevel 1 goto fail

python -m PyInstaller --onefile --noconsole --icon icon.ico --name FPS_Overlay fps_overlay.py
if errorlevel 1 goto fail

echo.
echo Done! Your program is at: dist\FPS_Overlay.exe
pause
exit /b 0

:fail
echo.
echo Build failed. Check that Python is installed and on PATH.
pause
exit /b 1

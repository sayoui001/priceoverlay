@echo off
rem Builds ..\PriceOverlay.exe and ..\PriceOverlay-folder.zip in its own Python environment
cd /d "%~dp0"
where uv >nul 2>&1
if %errorlevel%==0 (
    if not exist .venv uv venv .venv || exit /b 1
    uv pip install --python .venv\Scripts\python.exe -r src\requirements.txt pyinstaller==6.22.3 || exit /b 1
) else (
    if not exist .venv python -m venv .venv || exit /b 1
    .venv\Scripts\python -m pip install -r src\requirements.txt pyinstaller==6.22.3 || exit /b 1
)
.venv\Scripts\python -m PyInstaller --noconfirm --clean --distpath .. src\PriceOverlay.spec || exit /b 1
certutil -hashfile ..\PriceOverlay.exe SHA256
pause

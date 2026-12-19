@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Khong tim thay .venv, dang tao moi va cai dat thu vien...
    python -m venv .venv
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    echo Dang tai Camoufox Firefox + GeoIP...
    ".venv\Scripts\python.exe" -m camoufox fetch
)
".venv\Scripts\python.exe" app.py %*
pause

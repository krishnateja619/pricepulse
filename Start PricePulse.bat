@echo off
setlocal EnableExtensions
title PricePulse - E-commerce Price ^& Trend Tracker
cd /d "%~dp0"

echo ========================================================
echo   PricePulse - E-commerce Price ^& Trend Tracker
echo ========================================================
echo.

if exist ".venv\Scripts\python.exe" goto check_deps

echo [1/4] Checking for Python installation...
py -3 --version >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=py -3"
    goto create_venv
)

python --version >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python"
    goto create_venv
)

echo.
echo [ERROR] Python 3.10+ was not found on this computer.
echo Please install Python from https://www.python.org/downloads/
echo Make sure to check "Add Python to PATH" during installation.
echo.
pause
exit /b 1

:create_venv
echo [1/4] Creating virtual environment (.venv)...
%PY_CMD% -m venv .venv
if errorlevel 1 (
    echo [ERROR] Failed to create virtual environment.
    pause
    exit /b 1
)

:check_deps
if exist ".venv\.pricepulse_installed" goto check_db

echo [2/4] Installing dependencies (first run only, please wait)...
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
".venv\Scripts\python.exe" -m pip install -e .
if errorlevel 1 (
    echo.
    echo [ERROR] Failed to install Python dependencies.
    echo Check your internet connection and try double-clicking again.
    echo.
    pause
    exit /b 1
)
echo installed>".venv\.pricepulse_installed"

:check_db
if exist "data\pricepulse.db" goto start_server

echo [3/4] Seeding sample 1-year price history for instant demo...
".venv\Scripts\python.exe" -m pricepulse.cli seed --days 365
if errorlevel 1 (
    echo [WARNING] Could not seed demo data. You can click "Seed Demo Data" in the dashboard.
)

:start_server
echo.
echo [4/4] Starting PricePulse server...
echo.
echo   Dashboard: http://127.0.0.1:8000
echo   API Docs:  http://127.0.0.1:8000/docs
echo.
echo   Tip: To stop PricePulse, close this window or press Ctrl+C.
echo ========================================================
echo.

start "" /min cmd /c "ping -n 4 127.0.0.1 >nul && start http://127.0.0.1:8000"
".venv\Scripts\python.exe" -m pricepulse.cli serve --host 127.0.0.1 --port 8000

if errorlevel 1 (
    echo.
    echo [ERROR] Server stopped unexpectedly.
    echo If port 8000 is already in use, close the other window and try again.
    echo.
    pause
    exit /b 1
)

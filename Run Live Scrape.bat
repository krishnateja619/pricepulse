@echo off
setlocal EnableExtensions
title PricePulse - Run Live Scrape
cd /d "%~dp0"

echo ========================================================
echo   PricePulse - Running Live Playwright Scrape
echo ========================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [INFO] Please double-click "Start PricePulse.bat" once first
    echo to set up PricePulse before running a live scrape.
    echo.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pricepulse.cli scrape
if errorlevel 1 (
    echo.
    echo [WARNING] Scrape finished with errors.
    echo If Playwright Chromium is not installed yet, double-click
    echo "Install Live Scraper.bat" first and then retry.
    echo.
    pause
    exit /b 1
)

echo.
echo [SUCCESS] Live scrape completed! Open "Start PricePulse.bat" to view updated trends.
echo.
pause

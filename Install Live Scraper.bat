@echo off
setlocal EnableExtensions
title PricePulse - Install Live Scraper (Chromium)
cd /d "%~dp0"

echo ========================================================
echo   PricePulse - Install Playwright Chromium Browser
echo ========================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [INFO] Please double-click "Start PricePulse.bat" once first
    echo so it sets up the Python environment, then run this file.
    echo.
    pause
    exit /b 1
)

echo Downloading Chromium for live web scraping (one-time setup)...
echo.
".venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 (
    echo.
    echo [ERROR] Failed to install Playwright Chromium.
    echo Check your internet connection and try again.
    echo.
    pause
    exit /b 1
)

echo.
echo [SUCCESS] Chromium installed! You can now run live scrapes
echo from the dashboard button or by double-clicking "Run Live Scrape.bat".
echo.
pause

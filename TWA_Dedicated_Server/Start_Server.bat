@echo off
setlocal
chcp 65001 >nul 2>&1
cd /d "%~dp0"
title Total War: Arena - Open Dedicated Server

echo ========================================================================
echo   Total War: Arena - Open Dedicated Server [Windows]
echo ========================================================================
echo.

if not exist ".venv\Scripts\python.exe" goto create_venv
".venv\Scripts\python.exe" --version >nul 2>&1
if not errorlevel 1 goto check_deps
echo [INFO] Rebuilding stale .venv for this PC...
rmdir /s /q .venv >nul 2>&1

:create_venv
echo [1/2] Creating isolated Python virtual environment...
set "PY_CMD="
where py >nul 2>&1
if not errorlevel 1 (
    py -3 --version >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py -3"
)
if not defined PY_CMD (
    where python >nul 2>&1
    if not errorlevel 1 (
        python --version >nul 2>&1
        if not errorlevel 1 set "PY_CMD=python"
    )
)
if not defined PY_CMD (
    echo [ERROR] Python 3.10+ not found!
    echo         Download Python from https://www.python.org/downloads/
    echo         Make sure to check "Add Python to PATH" during installation.
    echo.
    pause
    exit /b 1
)

%PY_CMD% -m venv .venv
if errorlevel 1 (
    echo [ERROR] Failed to create .venv using %PY_CMD%
    echo.
    pause
    exit /b 1
)

:check_deps
".venv\Scripts\python.exe" -c "import aiohttp" >nul 2>&1
if not errorlevel 1 goto run_srv

echo [2/2] Installing dependencies from requirements.txt...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies from requirements.txt!
    echo         Check your internet connection and try again.
    echo.
    pause
    exit /b 1
)

:run_srv
if not exist "server\server_config.json" (
    if exist "server\server_config.example.json" (
        echo [INFO] Creating server\server_config.json from template...
        copy /Y "server\server_config.example.json" "server\server_config.json" >nul
    )
)
echo Starting Dedicated Server...
echo.
".venv\Scripts\python.exe" server\run_server.py
set "SRV_EXIT=%ERRORLEVEL%"
echo.
if not "%SRV_EXIT%"=="0" (
    echo [ERROR] Server exited with code %SRV_EXIT%. Check server\server.log for details.
) else (
    echo [INFO] Server stopped cleanly.
)
pause
exit /b %SRV_EXIT%

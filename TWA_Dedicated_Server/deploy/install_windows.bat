@echo off
setlocal
chcp 65001 >nul 2>&1
cd /d "%~dp0\.."
title Total War: Arena - Windows Server Installer

echo ========================================================================
echo   Total War: Arena - Windows Dedicated Server Installer
echo ========================================================================
echo.

echo [1/3] Checking Python and creating virtual environment...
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
    echo [ERROR] Python 3.10+ not found! Download from https://www.python.org/downloads/
    echo         Check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" %PY_CMD% -m venv .venv
if errorlevel 1 (
    echo [ERROR] Failed to create .venv!
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install Python packages from requirements.txt!
    pause
    exit /b 1
)

echo.
echo [2/3] Generating secure Admin API Key and Webhook Secret...
".venv\Scripts\python.exe" deploy\init_keys.py

echo.
echo [3/3] Opening ports in Windows Firewall [Administrator required]...
netsh advfirewall firewall delete rule name="TWA Server HTTP 8000" >nul 2>&1
netsh advfirewall firewall delete rule name="TWA Server XMPP 5222" >nul 2>&1
netsh advfirewall firewall delete rule name="TWA Server UDP Ping 55563" >nul 2>&1
netsh advfirewall firewall delete rule name="TWA Server TCP Relay 55564" >nul 2>&1
netsh advfirewall firewall delete rule name="TWA Server UDP Voice 55565" >nul 2>&1

netsh advfirewall firewall add rule name="TWA Server HTTP 8000" dir=in action=allow protocol=TCP localport=8000 >nul 2>&1
netsh advfirewall firewall add rule name="TWA Server XMPP 5222" dir=in action=allow protocol=TCP localport=5222 >nul 2>&1
netsh advfirewall firewall add rule name="TWA Server UDP Ping 55563" dir=in action=allow protocol=UDP localport=55563 >nul 2>&1
netsh advfirewall firewall add rule name="TWA Server TCP Relay 55564" dir=in action=allow protocol=TCP localport=55564 >nul 2>&1
netsh advfirewall firewall add rule name="TWA Server UDP Voice 55565" dir=in action=allow protocol=UDP localport=55565 >nul 2>&1
if errorlevel 1 (
    echo [INFO] Run this script as Administrator to open Windows Firewall ports automatically.
) else (
    echo   [OK] Opened ports 8000/TCP, 5222/TCP, 55563/UDP, 55564/TCP, 55565/UDP!
)

echo.
echo ========================================================================
echo   DONE! Start the server anytime using Start_Server.bat
echo   Control Center v2 : http://127.0.0.1:8000/admin2
echo   Admin Panel v1    : http://127.0.0.1:8000/admin
echo   Web Store         : http://127.0.0.1:8000/shop
echo ========================================================================
pause
exit /b 0

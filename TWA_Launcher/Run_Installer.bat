@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "TWA_Installer.exe" (
    start "" "TWA_Installer.exe"
) else (
    start "" pythonw launcher\installer_gui.py
)

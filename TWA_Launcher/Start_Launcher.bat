@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "TWA_Launcher.exe" (
    start "" "TWA_Launcher.exe"
) else (
    start "" pythonw launcher\launcher_gui.py
)

@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================================================
echo   Building TWA_Launcher.exe and TWA_Installer.exe via PyInstaller
echo ========================================================================

python -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name "TWA_Launcher" ^
    --icon "assets\twa_icon.ico" ^
    --add-data "client_patch;client_patch" ^
    --add-data "assets;assets" ^
    --distpath "." ^
    --workpath "_build_tmp\launcher" ^
    --specpath "." ^
    launcher\launcher_gui.py

python -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name "TWA_Installer" ^
    --icon "assets\twa_icon.ico" ^
    --add-data "client_patch;client_patch" ^
    --add-data "assets;assets" ^
    --distpath "." ^
    --workpath "_build_tmp\installer" ^
    --specpath "." ^
    launcher\installer_gui.py

rmdir /s /q "_build_tmp" 2>nul
del /q TWA_Launcher.spec TWA_Installer.spec 2>nul
echo.
echo [DONE] Built TWA_Launcher.exe and TWA_Installer.exe!
pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "VSDEV="
for /f "delims=" %%F in ('powershell -NoProfile -Command "(Get-ChildItem 'C:\Program Files (x86)\Microsoft Visual Studio','C:\Program Files\Microsoft Visual Studio' -Filter vcvars32.bat -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1).FullName"') do set "VSDEV=%%F"
if "%VSDEV%"=="" (
    echo [ERROR] MSVC vcvars32.bat not found! Install Visual Studio Build Tools ^(x86 C++^).
    exit /b 1
)
call "%VSDEV%" >nul
cl /nologo /O2 /MT /LD /EHsc /W3 /DNDEBUG online_platform_netease.cpp /Fe:online_platform_netease.Release.dll /link ws2_32.lib winmm.lib
if errorlevel 1 exit /b 1
del /q online_platform_netease.obj online_platform_netease.Release.exp online_platform_netease.Release.lib 2>nul
copy /y online_platform_netease.Release.dll ..\client_patch\online_platform_netease.Release.dll >nul
echo [OK] Built clean NetEase-free online_platform_netease.Release.dll!

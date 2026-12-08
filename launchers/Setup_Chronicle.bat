@echo off
setlocal EnableExtensions
title Chronicle (Dark Cloud PC port) setup
rem Put this file next to the ModManager folder. Drag your Dark Cloud (USA) .iso onto it, or double-click and type the path.
cd /d "%~dp0"
set "SRC=%~dp0Chronicle"
set "BASE=%~dp0ModManager\base"
set "ISO=%~1"

echo === Chronicle - Dark Cloud decompilation + native PC port ===
echo.

rem 1. Check the build tools (the build downloads its own compiler; these must be installed)
set MISSING=
where git >nul 2>&1 || set "MISSING=%MISSING% Git.Git"
where py >nul 2>&1 || where python >nul 2>&1 || set "MISSING=%MISSING% Python.Python.3.13"
where cmake >nul 2>&1 || if not exist "C:\Program Files\CMake\bin\cmake.exe" set "MISSING=%MISSING% Kitware.CMake"
where 7z >nul 2>&1 || if not exist "C:\Program Files\7-Zip\7z.exe" set "MISSING=%MISSING% 7zip.7zip"
where pwsh >nul 2>&1 || if not exist "C:\Program Files\PowerShell\7\pwsh.exe" set "MISSING=%MISSING% Microsoft.PowerShell"
if not "%MISSING%"=="" (
    echo These build tools are missing:%MISSING%
    choice /C YN /M "Install them now with winget"
    if errorlevel 2 (echo Install them yourself, then run this again. & pause & exit /b 1)
    for %%P in (%MISSING%) do winget install -e --id %%P --accept-source-agreements --accept-package-agreements
    echo.
    echo Tools installed. CLOSE this window and run Setup_Chronicle.bat again so it sees them.
    pause
    exit /b 0
)

rem 2. Get the source: Chronicle at the commit the mods were made against (ModManager\base\base.json), plus the base patch
if exist "%SRC%\build.bat" goto built
for /f "usebackq delims=" %%S in (`py -c "import json;print(json.load(open(r'%BASE%\base.json'))['chronicle']['commit'])"`) do set "SHA=%%S"
if not defined SHA (echo Could not read %BASE%\base.json - is the ModManager folder next to this file? & pause & exit /b 1)
echo Downloading Chronicle source...
git clone https://github.com/TheMoonPeople/Chronicle.git "%SRC%" || (echo Download failed. & pause & exit /b 1)
git -C "%SRC%" checkout -q %SHA% || (echo Checkout failed. & pause & exit /b 1)
git -C "%SRC%" submodule update --init --recursive || (echo Submodule download failed. & pause & exit /b 1)
git -C "%SRC%" apply "%BASE%\chronicle-base.patch" || (echo Base patch did not apply. & pause & exit /b 1)
:built

rem 3. Build (first time downloads ~1-2 GB of toolchain and takes a while)
echo.
echo Building the PC port (first build can take 10-30+ minutes)...
call "%SRC%\build.bat" windows-x64-release || (echo. & echo BUILD FAILED - screenshot this window. & pause & exit /b 1)

rem 4. Extract the game data from your own disc (once)
if exist "%SRC%\port\run\data" goto extracted
if not defined ISO set /p "ISO=Path to your Dark Cloud (USA) .iso: "
set "ISO=%ISO:"=%"
echo Extracting game data from "%ISO%"...
mkdir "%SRC%\port\run" 2>nul
"%SRC%\port\build\windows-x64-release\dcdata.exe" extract "%ISO%" "%SRC%\port\run\data" || (echo Extract failed. & pause & exit /b 1)
:extracted

rem 5. Play
echo Starting Dark Cloud (PC port)...
call "%SRC%\run.bat" windows-x64-release
pause

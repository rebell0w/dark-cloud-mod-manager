@echo off
rem Drag a shader pack .zip (or its folder) onto this file to install it into the PC port.
rem Double-click it with nothing dropped to turn shader packs off.
if "%~1"=="" (
    py "%~dp0ModManager\dcshaders.py" off
) else (
    py "%~dp0ModManager\dcshaders.py" build "%~1"
)
pause

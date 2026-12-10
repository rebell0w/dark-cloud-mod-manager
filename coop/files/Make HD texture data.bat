@echo off
rem Builds port\run\data_gfx (your game data plus the HD Textures and Remastered Textures mods, as hard links) for this co-op build.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher\make-gfx-data.ps1"
pause

@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\launcher.ps1" -Action stop
if errorlevel 1 echo [ERROR] Stop command failed.
echo.
pause

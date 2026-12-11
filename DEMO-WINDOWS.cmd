@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\launcher.ps1" -Action demo
if errorlevel 1 echo [ERROR] Demo incomplete. Read the message above.
echo.
pause

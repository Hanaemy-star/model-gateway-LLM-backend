@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\launcher.ps1" -Action failover
if errorlevel 1 echo [ERROR] Failover demo incomplete. Read the message above.
echo.
pause

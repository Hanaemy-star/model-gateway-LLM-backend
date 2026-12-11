@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\launcher.ps1" -Action start -Mode cpu
if errorlevel 1 (
  echo.
  echo [ERROR] Launch failed. Read the message above.
  pause
  exit /b 1
)
echo.
echo Gateway startup command finished. Press any key to close this window.
pause >nul

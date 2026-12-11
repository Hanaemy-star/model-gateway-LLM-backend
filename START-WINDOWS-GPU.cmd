@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\launcher.ps1" -Action start -Mode gpu
if errorlevel 1 (
  echo.
  echo [ERROR] GPU launch failed. Check NVIDIA WSL2 compatibility; use START-WINDOWS.cmd for CPU.
  pause
  exit /b 1
)
echo.
echo GPU startup command finished. Press any key to close this window.
pause >nul

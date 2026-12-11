@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\release\apply.ps1" -Push
set "EXITCODE=%ERRORLEVEL%"
echo.
if NOT "%EXITCODE%"=="0" (
  echo [ERROR] Validation or publication did not complete. Copy the full last error output.
) else (
  echo [OK] Local checks passed and changes pushed to GitHub. Verify the Actions run.
)
echo Press any key to close this window.
pause >nul
exit /b %EXITCODE%

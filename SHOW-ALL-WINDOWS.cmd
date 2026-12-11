@echo off
cd /d "%~dp0"
echo [1/2] Starting real Docker stack (CPU mode)...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\launcher.ps1" -Action start -Mode cpu
if errorlevel 1 goto failed
echo.
echo [2/2] Running live demonstration and opening the results dashboard...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\launcher.ps1" -Action demo
if errorlevel 1 goto failed
echo.
echo [OK] Gateway is ready. Swagger, Grafana and Prometheus are accessible.
echo Close this window after your demonstration; containers keep running.
pause
exit /b 0
:failed
echo.
echo [ERROR] See the detailed error above. No fake demo was generated.
pause
exit /b 1

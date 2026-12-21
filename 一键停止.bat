@echo off
setlocal

rem FrontierAI exhibition demo - stop all services.
set "ROOT=%~dp0"

echo ========================================
echo   FrontierAI Exhibition Demo - STOP
echo ========================================
echo.

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\stop_pick_demo.ps1"
set "EXIT_CODE=%ERRORLEVEL%"

if "%EXIT_CODE%"=="0" (
    echo Stop command completed.
) else (
    echo STOP FAILED. Error code: %EXIT_CODE%
)
echo.
pause
exit /b %EXIT_CODE%

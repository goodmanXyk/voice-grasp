@echo off
setlocal

rem FrontierAI exhibition demo - start all services.
set "ROOT=%~dp0"

echo ========================================
echo   FrontierAI Exhibition Demo - START
echo ========================================
echo Starting TMS, camera, YOLOX, Agent, Worker and ASR...
echo.

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\start_pick_demo.ps1"
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo START FAILED. Error code: %EXIT_CODE%
    echo Check D:\dongmeng\logs\ for details.
) else (
    echo Start command completed. Agent and TMS pages should open.
    echo Agent: http://192.168.10.243:8200/
    echo TMS:   http://192.168.10.243:3100/
)
echo.
pause
exit /b %EXIT_CODE%

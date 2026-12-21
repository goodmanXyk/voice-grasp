@echo off
setlocal
set "ROOT=%~dp0.."
set "LABELIMG=C:\Users\admin\miniconda3\envs\yolo-obb\Scripts\labelImg.exe"
if not exist "%LABELIMG%" (
    echo labelImg not found: %LABELIMG%
    pause
    exit /b 1
)
start "" "%LABELIMG%" "%ROOT%\dataset\JPEGImages" "%ROOT%\dataset\classes.txt" "%ROOT%\dataset\Annotations"

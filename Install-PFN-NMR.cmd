@echo off
setlocal
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0install-local.ps1" -Interactive
if errorlevel 1 (
    pause
    exit /b 1
)
pause

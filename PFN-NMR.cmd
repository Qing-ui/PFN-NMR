@echo off
setlocal
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0start-local.ps1" -OpenBrowser -InstallIfNeeded
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%

@echo off
rem WonderMeet Windows launcher.
rem Double-click to start; or from a terminal: start.cmd -Port 8001
setlocal
pushd "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
set "CODE=%ERRORLEVEL%"
popd
if not "%CODE%"=="0" pause
endlocal
exit /b %CODE%

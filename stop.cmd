@echo off
rem WonderMeet Windows stopper.
rem Double-click to stop; or from a terminal: stop.cmd -StopBroker
setlocal
pushd "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop.ps1" %*
set "CODE=%ERRORLEVEL%"
popd
if not "%CODE%"=="0" pause
endlocal
exit /b %CODE%
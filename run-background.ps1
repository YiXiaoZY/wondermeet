# Background entry point for the WonderMeet scheduled task.
# It preserves startup diagnostics in the project folder while start.ps1 keeps
# the Uvicorn process alive for the lifetime of the task.
$ErrorActionPreference = 'Continue'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot
& (Join-Path $ProjectRoot 'start.ps1') -Mqtt *> (Join-Path $ProjectRoot 'platform-startup.log')
exit $LASTEXITCODE

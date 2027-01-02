# Installs the amplifier playback agent for the current Windows user and starts it.
# Put the shared secret (WONDERMEET_MUSIC_TOKEN on the platform) in a file first;
# it is moved into the install folder and never passed on the command line.
param(
    [Parameter(Mandatory)][string]$Server,
    [Parameter(Mandatory)][string]$Device,
    [string]$Folder = 'D:\WonderMeetMusic',
    [string]$TokenFile,
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'WonderMeetMusic')
)
$ErrorActionPreference = 'Stop'
$task = 'WonderMeetMusic'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$exe = Join-Path $InstallDir 'MusicAgent.exe'
$secret = Join-Path $InstallDir 'token.txt'

if (Get-ScheduledTask $task -ErrorAction SilentlyContinue) { Stop-ScheduledTask $task }
Get-Process MusicAgent -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe } | Stop-Process -Force -ErrorAction SilentlyContinue
# A stopping process keeps its exe locked for a moment.
for ($i = 0; (Test-Path $exe); $i++) {
    try { [IO.File]::Open($exe, 'Open', 'ReadWrite', 'None').Close(); break }
    catch { if ($i -ge 50) { throw "$exe is still in use" }; Start-Sleep -Milliseconds 200 }
}
New-Item -ItemType Directory -Force $InstallDir, $Folder | Out-Null
& (Join-Path $PSScriptRoot 'build.ps1') -OutDir $InstallDir

if ($TokenFile) { Move-Item -Force $TokenFile $secret }
if (-not (Test-Path $secret)) { throw 'No token: pass -TokenFile on the first install' }
& icacls $secret /inheritance:r /grant:r "${user}:F" 'SYSTEM:F' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not restrict access to token.txt' }
$config = @{ server = $Server; device = $Device; folder = $Folder } | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $InstallDir 'config.json'), $config)

# Bluetooth audio belongs to the signed-in session, so this runs at logon, not as a service.
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask $task -Force -Settings $settings `
    -Action (New-ScheduledTaskAction -Execute $exe -WorkingDirectory $InstallDir) `
    -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $user) `
    -Principal (New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive) | Out-Null
Start-ScheduledTask $task
Start-Sleep 5
Get-Content (Join-Path $InstallDir 'agent.log') -Encoding utf8 -Tail 5
"Task state: $((Get-ScheduledTask $task).State)"

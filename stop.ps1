# WonderMeet Windows stopper — stops the backend started by start.ps1.
# Usage:
#   .\stop.ps1                 # stop every WonderMeet backend started from this directory
#   .\stop.ps1 -Port 8001      # only the backend launched with --port 8001
#   .\stop.ps1 -DryRun         # show what would be stopped, change nothing
#   .\stop.ps1 -StopBroker     # additionally stop the MQTT broker on 1883
#                              # (service needs an admin shell; dev brokers do not)

[CmdletBinding()]
param(
    [int]$Port = 0,
    [switch]$StopBroker,
    [switch]$DryRun,
    [switch]$Quiet
)

$ErrorActionPreference = 'Continue'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

function Write-Step($text) { if (-not $Quiet) { Write-Host "==> $text" -ForegroundColor Cyan } }
function Write-Ok($text) { Write-Host $text -ForegroundColor Green }
function Write-Warn2($text) { Write-Host $text -ForegroundColor Yellow }
function Write-Err2($text) { Write-Host "停止失败：$text" -ForegroundColor Red }

# ---------------------------------------------------------------- .env ----
# Env: changes outlive the script in the same PowerShell window. Drop what the last
# start.ps1/stop.ps1 run loaded, so a setting commented out or deleted in .env is
# really gone. Variables set by hand in the window are not in the list and stay.
foreach ($name in "$env:_WM_DOTENV_KEYS".Split(';')) {
    if ($name) { Remove-Item -Path "Env:$name" -ErrorAction SilentlyContinue }
}
$dotenvKeys = @()
if (Test-Path '.env') {
    foreach ($raw in Get-Content '.env' -Encoding UTF8) {
        $line = $raw.Trim()
        if (-not $line -or $line.StartsWith('#')) { continue }
        if ($line -notmatch '^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') { continue }
        $key, $value = $Matches[1], $Matches[2].Trim()
        if ($value.Length -ge 2 -and (($value[0] -eq '"' -and $value[-1] -eq '"') -or ($value[0] -eq "'" -and $value[-1] -eq "'"))) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        Set-Item -Path "Env:$key" -Value $value
        # Only our own settings: never unset something like PATH.
        if ($key -match '^(WONDERMEET_\w+|PORT|HOST)$') { $dotenvKeys += $key }
    }
}
$env:_WM_DOTENV_KEYS = $dotenvKeys -join ';'

$filterByPort = $Port -gt 0
$effectivePort = if ($filterByPort) { $Port } elseif ($env:PORT) { [int]$env:PORT } else { 8000 }

# ------------------------------------------------- find project backends ----
# The venv's Scripts\python.exe is a redirector that spawns the real interpreter,
# and uvicorn's listening socket belongs to that CHILD. Match both by command line
# (the child keeps the .venv-win path in its command line) and kill the whole tree.
$venvPath = (Join-Path $ProjectRoot '.venv-win').ToLowerInvariant()
$portablePath = (Join-Path $ProjectRoot '.runtime').ToLowerInvariant()
$roots = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | Where-Object {
    $cmd = if ($_.CommandLine) { $_.CommandLine.ToLowerInvariant() } else { '' }
    $exe = if ($_.ExecutablePath) { $_.ExecutablePath.ToLowerInvariant() } else { '' }
    $isProject = $exe.StartsWith($venvPath) -or $cmd.Contains($venvPath) -or
        $exe.StartsWith($portablePath) -or $cmd.Contains($portablePath)
    if (-not $isProject) { return $false }
    if ($cmd -notmatch 'uvicorn' -or $cmd -notmatch 'backend\.app\.main') { return $false }
    if ($filterByPort -and $cmd -notmatch "--port\s+$effectivePort(\s|$)") { return $false }
    return $true
})

function Get-ProcessTree([int]$rootPid) {
    $result = New-Object System.Collections.Generic.List[int]
    $queue = New-Object System.Collections.Generic.Queue[int]
    $queue.Enqueue($rootPid)
    while ($queue.Count -gt 0) {
        $current = $queue.Dequeue()
        if ($result.Contains($current)) { continue }
        $result.Add($current)
        foreach ($child in @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$current" -ErrorAction SilentlyContinue)) {
            $queue.Enqueue([int]$child.ProcessId)
        }
    }
    return $result
}

$targets = New-Object System.Collections.Generic.List[int]
foreach ($proc in $roots) {
    foreach ($treePid in (Get-ProcessTree $proc.ProcessId)) {
        if (-not $targets.Contains($treePid)) { $targets.Add($treePid) }
    }
}

$stoppedCount = 0
if ($roots.Count -eq 0) {
    $scope = if ($filterByPort) { "端口 $effectivePort 上" } else { '由本目录启动的' }
    Write-Step "没有发现${scope} WonderMeet 后端进程"
} else {
    foreach ($proc in $roots) {
        $portInCmd = if ($proc.CommandLine -match '--port\s+(\d+)') { $Matches[1] } else { '?' }
        Write-Step "后端 PID $($proc.ProcessId)（端口 $portInCmd）"
    }
    if ($DryRun) {
        Write-Step "[DryRun] 将结束这些 PID：$($targets -join ', ')；不做任何修改"
    } else {
        # Stop children before parents so nothing is orphaned holding the port.
        foreach ($targetPid in ($targets | Sort-Object -Descending)) {
            Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
        }
        $stoppedCount = $roots.Count
        Start-Sleep -Milliseconds 800
    }
}

# ------------------------------------------------- go2rtc video gateway ----
# go2rtc is a child of the backend and normally dies with the tree above; this
# also catches one left behind by a crashed backend (it would block port 1984).
$go2rtcDir = (Join-Path $ProjectRoot 'tools\go2rtc').ToLowerInvariant()
$orphans = @(Get-CimInstance Win32_Process -Filter "Name='go2rtc.exe'" -ErrorAction SilentlyContinue | Where-Object {
    $_.ExecutablePath -and $_.ExecutablePath.ToLowerInvariant().StartsWith($go2rtcDir)
})
foreach ($proc in $orphans) {
    if ($DryRun) { Write-Step "[DryRun] 将结束视频网关 go2rtc PID $($proc.ProcessId)"; continue }
    Write-Step "结束视频网关 go2rtc PID $($proc.ProcessId)"
    Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
}

# ------------------------------------------------------- port verification ----
function Test-PortInUse([string]$targetHost, [int]$targetPort) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($targetHost, $targetPort, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(500)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch { return $false } finally { $client.Close() }
}

if ($DryRun) {
    $state = if (Test-PortInUse '127.0.0.1' $effectivePort) { '仍在监听' } else { '已空闲' }
    Write-Step "[DryRun] 端口 $effectivePort $state"
} elseif (Test-PortInUse '127.0.0.1' $effectivePort) {
    $owner = (Get-NetTCPConnection -LocalPort $effectivePort -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty OwningProcess)
    $name = (Get-Process -Id $owner -ErrorAction SilentlyContinue).ProcessName
    if ($name -match 'python') {
        Write-Warn2 "端口 $effectivePort 仍被 $name (PID $owner) 占用，可能不是本目录的后端，请自行确认后再关闭。"
    } else {
        Write-Warn2 "端口 $effectivePort 被其他程序占用（$name，PID $owner），未做处理。"
    }
    exit 1
} else {
    Write-Step "端口 $effectivePort 已释放"
}

# ---------------------------------------------------------------- broker ----
$brokerStopFailed = $false
$listeners = @(Get-NetTCPConnection -LocalPort 1883 -State Listen -ErrorAction SilentlyContinue)
if ($listeners.Count -eq 0) {
    Write-Step 'MQTT Broker（1883）未在监听了'
} else {
    $svc = Get-CimInstance Win32_Service -Filter "Name='mosquitto'" -ErrorAction SilentlyContinue
    $servicePid = if ($svc) { $svc.ProcessId } else { $null }
    foreach ($entry in $listeners) {
        $proc = Get-Process -Id $entry.OwningProcess -ErrorAction SilentlyContinue
        $label = "$($proc.ProcessName) (PID $($entry.OwningProcess)) @ $($entry.LocalAddress):1883"

        if ($entry.OwningProcess -eq $servicePid) {
            if (-not $StopBroker) {
                Write-Step "保留 Mosquitto 服务（$label）——它是开机自启的，机器人可能还在用；需要停就加 -StopBroker"
                continue
            }
            if ($DryRun) {
                Write-Step "[DryRun] 将停止 Mosquitto 服务"
                continue
            }
            Write-Step '停止 Mosquitto 服务'
            Stop-Service mosquitto -Force -ErrorAction SilentlyContinue
            $state = (Get-Service mosquitto -ErrorAction SilentlyContinue).Status
            if ($state -eq 'Stopped') {
                Write-Ok 'Mosquitto 服务已停止'
            } else {
                Write-Err2 "停止 Mosquitto 服务失败（状态：$state）——服务控制需要管理员权限，请在管理员 PowerShell 里执行：Stop-Service mosquitto -Force"
                $brokerStopFailed = $true
            }
        } elseif ($StopBroker -and -not $DryRun) {
            Write-Step "停止开发用 Broker $label"
            Stop-Process -Id $entry.OwningProcess -Force -ErrorAction SilentlyContinue
        } elseif ($StopBroker) {
            Write-Step "[DryRun] 将停止开发用 Broker $label"
        } else {
            Write-Step "保留开发用 Broker（$label）；需要停就加 -StopBroker"
        }
    }
}

# ---------------------------------------------------------------- summary ----
if ($DryRun) {
    Write-Host ''
    Write-Ok '[DryRun] 仅预览，没有改动任何进程。'
    exit 0
}

Write-Host ''
if ($brokerStopFailed) {
    if ($stoppedCount -gt 0) { Write-Ok '后端已停止；Broker 仍需管理员权限处理（见上）。' }
    else { Write-Warn2 '后端本来就没有在运行；Broker 仍需管理员权限处理（见上）。' }
    exit 1
}
if ($stoppedCount -gt 0) { Write-Ok 'WonderMeet 后端已停止（含子进程）。' }
else { Write-Ok 'WonderMeet 后端本来就没有在运行，无需停止。' }
Write-Host "重新启动：.\start.ps1$(if ($env:WONDERMEET_MQTT_HOST) { ' -Mqtt' })"
exit 0

# WonderMeet Windows launcher — PowerShell equivalent of start.sh
# Usage:
#   .\start.ps1                 # http://localhost:8000 (LAN accessible)
#   .\start.ps1 -Port 8001
#   .\start.ps1 -Mqtt           # connect to the MQTT broker from .env (Python transport)
#   .\start.ps1 -Rebuild        # force npm ci + npm run build of the frontend

[CmdletBinding()]
param(
    [int]$Port = 0,
    [string]$BindHost = '',
    [switch]$Mqtt,
    [switch]$Rebuild
)

# Windows PowerShell 5.1 turns native-command stderr into terminating errors under
# 'Stop'; keep 'Continue' and check $LASTEXITCODE explicitly instead.
$ErrorActionPreference = 'Continue'
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

function Write-Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Write-Fail($text) { Write-Host "启动失败：$text" -ForegroundColor Red; exit 1 }

# ---------------------------------------------------------------- .env ----
# start.sh does `set -a; source .env`; do the same without evaluating shell code.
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

# Takeover control is on by default (same as start.sh); .env can disable it with 0.
if (-not $env:WONDERMEET_CONTROL_ENABLED) { $env:WONDERMEET_CONTROL_ENABLED = '1' }

if ($Port -le 0) { $Port = if ($env:PORT) { [int]$env:PORT } else { 8000 } }
if (-not $BindHost) { $BindHost = if ($env:HOST) { $env:HOST } else { '0.0.0.0' } }
if ($Port -lt 1 -or $Port -gt 65535) { Write-Fail 'PORT 必须是 1–65535 之间的整数。' }

# ------------------------------------------------------------- python ----
# The bundled/Linux .venv is not usable on Windows. A deployed copy may include
# a self-contained Windows runtime in .runtime; otherwise use .venv-win.
$PortablePython = Join-Path $ProjectRoot '.runtime\python.exe'
$VenvPython = Join-Path $ProjectRoot '.venv-win\Scripts\python.exe'

function Test-Python($exe) {
    if (-not $exe) { return $false }
    & $exe -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
    return ($LASTEXITCODE -eq 0)
}

if (Test-Path $PortablePython) {
    $PythonExe = $PortablePython
    $PortableDlls = Join-Path $ProjectRoot '.runtime\Library\bin'
    if (Test-Path $PortableDlls) { $env:PATH = "$PortableDlls;$env:PATH" }
    Write-Step '使用项目自带的 Windows Python 运行环境'
} elseif (-not (Test-Path $VenvPython)) {
    $candidates = @()
    if ($env:WONDERMEET_PYTHON) { $candidates += $env:WONDERMEET_PYTHON }
    $candidates += (Get-Command python, python3, py -All -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
    $candidates += 'C:\ProgramData\anaconda3\python.exe'
    $candidates += (Get-ChildItem "$env:LOCALAPPDATA\Programs\Python" -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { Join-Path $_.FullName 'python.exe' })

    $basePython = $null
    foreach ($candidate in ($candidates | Where-Object { $_ } | Select-Object -Unique)) {
        if (Test-Python $candidate) { $basePython = $candidate; break }
    }
    if (-not $basePython) {
        Write-Fail '没有找到 Python 3.10+。请先安装 Python（勾选 Add python.exe to PATH），或用环境变量 WONDERMEET_PYTHON 指定解释器路径。'
    }
    Write-Step "使用 Python：$basePython"
    & $basePython -m venv .venv-win
    if ($LASTEXITCODE -ne 0) { Write-Fail '创建 .venv-win 虚拟环境失败。' }
    $PythonExe = $VenvPython
} else {
    $PythonExe = $VenvPython
}

if (-not (Test-Python $PythonExe)) { Write-Fail '项目 Python 运行环境不可用。' }

& $PythonExe -c "import fastapi, uvicorn, httpx, paho.mqtt.client" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Step '安装 Python 依赖…'
    & $PythonExe -m pip install -q --disable-pip-version-check -r backend\requirements.txt
    if ($LASTEXITCODE -ne 0) { Write-Fail 'pip 安装依赖失败，请检查网络或代理。' }
}

# --------------------------------------------------------------- mqtt ----
# The C++ ROS2 receiver in bridge/ros2_ws is a Linux binary; it cannot run here.
# Default to the documented HTTP/offline mode, or Python transport with -Mqtt.
if (-not $Mqtt) {
    if ($env:WONDERMEET_MQTT_HOST) {
        Write-Host "提示：已忽略 .env 中的 WONDERMEET_MQTT_HOST=$($env:WONDERMEET_MQTT_HOST)（Windows 下 C++ ROS2 接收节点不可用）。需要 MQTT 请用 .\start.ps1 -Mqtt。" -ForegroundColor Yellow
    }
    $env:WONDERMEET_MQTT_HOST = ''
} else {
    if (-not $env:WONDERMEET_MQTT_HOST) { Write-Fail '.env 中没有 WONDERMEET_MQTT_HOST，无法启用 MQTT。' }
    $env:WONDERMEET_MQTT_TRANSPORT = 'python'
    Write-Step "MQTT（Python 传输）：$($env:WONDERMEET_MQTT_HOST):$($env:WONDERMEET_MQTT_PORT)"
}

# ----------------------------------------------------------- frontend ----
$DistIndex = Join-Path $ProjectRoot 'frontend\dist\index.html'
if ($Rebuild -or -not (Test-Path $DistIndex)) {
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        if (Test-Path $DistIndex) {
            Write-Host '提示：未找到 npm，跳过前端构建，继续使用现有 frontend/dist。' -ForegroundColor Yellow
        } else {
            Write-Fail '缺少 frontend/dist 且未找到 npm。请安装 Node.js 20.19+ / 22.12+。'
        }
    } else {
        Write-Step '构建前端（npm ci + npm run build）…'
        Push-Location frontend
        try {
            # node_modules is platform-specific; a Linux copy cannot be reused on Windows.
            & npm ci
            if ($LASTEXITCODE -ne 0) { Write-Fail 'npm 安装前端依赖失败。' }
            & npm run build
            if ($LASTEXITCODE -ne 0) { Write-Fail '前端构建失败。' }
        } finally { Pop-Location }
    }
}

# ----------------------------------------------------------- port/run ----
function Test-PortInUse([string]$targetHost, [int]$targetPort) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($targetHost, $targetPort, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(600)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch { return $false } finally { $client.Close() }
}

$localHost = if ($BindHost -eq '0.0.0.0' -or $BindHost -eq '::') { '127.0.0.1' } else { $BindHost }
$base = "http://${localHost}:$Port"

$HealthProbe = 'import sys, urllib.request; o = urllib.request.build_opener(urllib.request.ProxyHandler({})); sys.stdout.write(o.open(sys.argv[1] + ''/api/v1/health'', timeout=2).read().decode())'

if (Test-PortInUse $localHost $Port) {
    $healthJson = (& $PythonExe -c $HealthProbe $base) 2>$null
    $running = $null
    if ($LASTEXITCODE -eq 0 -and $healthJson) {
        try { $running = ($healthJson | Out-String) | ConvertFrom-Json } catch { $running = $null }
    }
    if ($running -and $running.name -eq 'WonderMeet' -and $running.status -eq 'ok') {
        $existing = "$($running.project_root)".Trim()
        if ($existing -and ([System.IO.Path]::GetFullPath($existing) -ne [System.IO.Path]::GetFullPath($ProjectRoot))) {
            Write-Fail "该端口运行的是另一个目录的 WonderMeet：$existing。请停止旧服务后重试，或用 -Port 8001。"
        }
        Write-Host ''
        Write-Host 'WonderMeet 已在运行，无需重复启动。' -ForegroundColor Green
        Write-Host "电脑访问：http://localhost:$Port"
        Write-Host "接口文档：http://localhost:$Port/docs"
        exit 0
    }
    Write-Fail "$localHost`:$Port 已被其他程序占用。请换一个端口，例如： .\start.ps1 -Port 8001"
}

$lanIps = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
    Select-Object -ExpandProperty IPAddress -Unique)

Write-Host ''
Write-Host 'WonderMeet 本地工作台' -ForegroundColor Green
Write-Host "电脑访问：http://localhost:$Port"
Write-Host "接口文档：http://localhost:$Port/docs"
foreach ($ip in $lanIps) { Write-Host "手机访问：http://${ip}:$Port（连接同一 Wi-Fi，防火墙需允许 $Port 端口）" }
$go2rtcBin = if ($env:WONDERMEET_GO2RTC_BIN) { $env:WONDERMEET_GO2RTC_BIN } else { Join-Path $ProjectRoot 'tools\go2rtc\go2rtc.exe' }
$webrtcPort = if ($env:WONDERMEET_WEBRTC_PORT) { $env:WONDERMEET_WEBRTC_PORT } else { 8555 }
if ($env:WONDERMEET_GO2RTC_BIN -eq '0') {
    Write-Host '场馆视频：已按 .env 关闭视频网关。'
} elseif (-not (Test-Path $go2rtcBin)) {
    Write-Host "场馆视频：未找到 $go2rtcBin，视频网关不启动（安装方法见 docs/user-guide.zh-CN.md「场馆监控视频」）。" -ForegroundColor Yellow
} elseif (-not $env:WONDERMEET_CAMERA_PASSWORD) {
    Write-Host '场馆视频：.env 未设置 WONDERMEET_CAMERA_PASSWORD，视频网关不启动。' -ForegroundColor Yellow
} else {
    Write-Host "场馆视频：go2rtc 随后端启动，WebRTC 端口 $webrtcPort（TCP/UDP；手机观看需在防火墙放行）。"
}
Write-Host 'Ctrl+C 停止服务。'
Write-Host ''

& $PythonExe -m uvicorn backend.app.main:app --host $BindHost --port $Port
exit $LASTEXITCODE

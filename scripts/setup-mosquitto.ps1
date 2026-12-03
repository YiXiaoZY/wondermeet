# One-shot setup for the Mosquitto Broker installed by `winget install EclipseFoundation.Mosquitto`.
# Must run in an ADMIN PowerShell (service control + Program Files are protected):
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup-mosquitto.ps1
#
# What it does:
#   1. backs up C:\Program Files\mosquitto\mosquitto.conf once
#   2. appends `listener 1883 0.0.0.0` + `allow_anonymous true` (idempotent)
#   3. stops stray brokers holding 0.0.0.0:1883 (amqtt / manually started mosquitto.exe)
#   4. restarts the mosquitto service and verifies it listens on 0.0.0.0:1883
#   5. adds an inbound firewall rule for 1883 (harmless when the firewall is off)

[CmdletBinding()]
param([switch]$DryRun)

$ErrorActionPreference = 'Continue'
$Conf = 'C:\Program Files\mosquitto\mosquitto.conf'
$Service = 'mosquitto'
$Port = 1883
$Block = @(
    '',
    '# --- WonderMeet: LAN MQTT for robot telemetry (trusted LAN only) ---',
    "listener $Port 0.0.0.0",
    'allow_anonymous true'
)

function Write-Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Write-Warn2($text) { Write-Host "!!  $text" -ForegroundColor Yellow }
function Write-Err2($text) { Write-Host "启动失败：$text" -ForegroundColor Red }

function Test-Admin {
    return ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Path $Conf)) {
    Write-Err2 "找不到 $Conf，请先执行 winget install EclipseFoundation.Mosquitto"
    exit 1
}
if (-not (Test-Admin)) {
    Write-Err2 @'
需要管理员权限（停止/启动服务、写入 Program Files）。
请右键「终端 / PowerShell」→「以管理员身份运行」，再执行：

  cd C:\Users\23660\Desktop\wondermeet
  powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup-mosquitto.ps1
'@
    exit 1
}

# ------------------------------------------------------------------ config ----
$lines = Get-Content $Conf
$hasListener = $lines | Where-Object { $_ -match '^\s*listener\s+1883\s+0\.0\.0\.0\s*$' }
$hasAnonymous = $lines | Where-Object { $_ -match '^\s*allow_anonymous\s+true\s*$' }

if ($hasListener -and $hasAnonymous) {
    Write-Step 'mosquitto.conf 已包含 listener 与 allow_anonymous，跳过修改'
} elseif ($DryRun) {
    Write-Step "[DryRun] 将向 $Conf 追加：`n$($Block -join "`n")"
} else {
    $backup = "$Conf.bak-wondermeet"
    if (-not (Test-Path $backup)) {
        Copy-Item $Conf $backup
        Write-Step "已备份原配置：$backup"
    }
    if (-not $hasListener) { Add-Content -Path $Conf -Value "listener $Port 0.0.0.0" -Encoding ASCII }
    if (-not $hasAnonymous) { Add-Content -Path $Conf -Value 'allow_anonymous true' -Encoding ASCII }
    Write-Step '已写入 listener 1883 0.0.0.0 与 allow_anonymous true'
}

# ------------------------------------------------------------ stray brokers ----
$servicePid = $null
$svc = Get-CimInstance Win32_Service -Filter "Name='$Service'" -ErrorAction SilentlyContinue
if ($svc) { $servicePid = $svc.ProcessId }

$strays = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -eq '0.0.0.0' -and $_.OwningProcess -ne $servicePid } |
    Select-Object -ExpandProperty OwningProcess -Unique)

foreach ($pidOwner in $strays) {
    $proc = Get-Process -Id $pidOwner -ErrorAction SilentlyContinue
    if (-not $proc) { continue }
    $description = "$($proc.ProcessName) (PID $pidOwner)"
    if ($DryRun) {
        Write-Step "[DryRun] 将停止占用 0.0.0.0:$Port 的 $description"
    } else {
        Write-Step "停止占用 0.0.0.0:$Port 的 $description"
        Stop-Process -Id $pidOwner -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
    }
}

# ----------------------------------------------------------------- service ----
if ($DryRun) {
    Write-Step "[DryRun] 将重启服务 $Service 并校验 0.0.0.0:$Port"
} else {
    Write-Step "重启服务 $Service"
    if ($svc -and $svc.State -eq 'Running') { Stop-Service $Service -Force -ErrorAction SilentlyContinue }
    Start-Service $Service -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2

    $state = (Get-Service $Service -ErrorAction SilentlyContinue).Status
    if ($state -ne 'Running') {
        Write-Err2 "服务 $Service 未能启动（当前状态：$state）。请检查 1883 是否被其他程序占用：`n  Get-NetTCPConnection -LocalPort $Port -State Listen"
        exit 1
    }
}

# --------------------------------------------------------------- firewall ----
$rule = Get-NetFirewallRule -DisplayName 'WonderMeet-MQTT' -ErrorAction SilentlyContinue
if ($rule) {
    Write-Step '防火墙规则 WonderMeet-MQTT 已存在'
} elseif ($DryRun) {
    Write-Step "[DryRun] 将新增防火墙入站规则 WonderMeet-MQTT (TCP $Port)"
} else {
    New-NetFirewallRule -DisplayName 'WonderMeet-MQTT' -Direction Inbound -Protocol TCP -LocalPort $Port -Action Allow -ErrorAction SilentlyContinue | Out-Null
    Write-Step "已新增防火墙入站规则 WonderMeet-MQTT (TCP $Port)"
}

# --------------------------------------------------------------- verify ----
$listen = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -eq '0.0.0.0' }
Write-Host ''
if ($listen) {
    Write-Host "Mosquitto 已在 0.0.0.0:$Port 监听（PID $($listen.OwningProcess)）。" -ForegroundColor Green
    $ips = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
        Select-Object -ExpandProperty IPAddress -Unique)
    foreach ($ip in $ips) { Write-Host "机器人 Broker 地址：$ip`:$Port" }
    Write-Host ''
    Write-Host '接下来：'
    Write-Host '  1. 停掉手动启动的 mosquitto.exe（如果有），服务已足够'
    Write-Host '  2. .\start.ps1 -Mqtt'
    Write-Host "  3. 自检：.\.venv-win\Scripts\python.exe scripts\publish_test_telemetry.py"
} else {
    Write-Err2 "服务已启动但没有在 0.0.0.0:$Port 监听，请查看 %PROGRAMDATA%\mosquitto 或事件查看器中的 Mosquitto 日志"
    exit 1
}
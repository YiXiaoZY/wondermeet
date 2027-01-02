# Builds MusicAgent.exe with the C# compiler that ships with Windows.
param([string]$OutDir = (Join-Path $PSScriptRoot 'bin'))
$ErrorActionPreference = 'Stop'
$fw = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319'
$wm = Join-Path $env:windir 'System32\WinMetadata'
New-Item -ItemType Directory -Force $OutDir | Out-Null
$references = @('Windows.Devices', 'Windows.Foundation', 'Windows.Media', 'Windows.Storage' | ForEach-Object { "/r:$wm\$_.winmd" })
$references += @('System.Runtime', 'System.Runtime.WindowsRuntime', 'System.Runtime.InteropServices.WindowsRuntime',
    'System.Web.Extensions', 'Microsoft.VisualBasic' | ForEach-Object { "/r:$fw\$_.dll" })
& "$fw\csc.exe" /nologo /codepage:65001 /target:winexe /platform:x64 "/out:$OutDir\MusicAgent.exe" @references (Join-Path $PSScriptRoot 'MusicAgent.cs')
if ($LASTEXITCODE -ne 0) { throw 'MusicAgent.cs failed to compile' }

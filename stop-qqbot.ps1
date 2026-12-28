<#
Stop the QQ dual-model bot stack by the listening ports it owns.
QQ itself is left running.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Continue'

function Stop-PortOwner([int]$Port, [string]$Match) {
    $conns = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
    $pids = @($conns | Select-Object -ExpandProperty OwningProcess -Unique)
    foreach ($procId in $pids) {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
        if (-not $proc) { continue }
        $cmd = [string]$proc.CommandLine
        if ($cmd -match $Match) {
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
            Write-Host "[$Port] stopped pid=$procId"
        } else {
            Write-Host "[$Port] skip pid=$procId (not matching '$Match')"
        }
    }
}

Stop-PortOwner 6198 'relay\.py'
Stop-PortOwner 6185 'astrbot'
Stop-PortOwner 6199 'astrbot'
Stop-PortOwner 5099 'snowluma|index\.mjs'
$proactivePidFile = (Join-Path $PSScriptRoot 'logs\proactive.pid')
if (Test-Path $proactivePidFile) {
    $pidText = (Get-Content $proactivePidFile -Encoding UTF8 -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($pidText -match '^\d+$') {
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$pidText)" -ErrorAction SilentlyContinue
        if ($p -and $p.CommandLine -match 'proactive\.py') {
            Stop-Process -Id ([int]$pidText) -Force -ErrorAction SilentlyContinue
            Write-Host "[proactive] stopped pid=$pidText"
        }
    }
    Remove-Item $proactivePidFile -Force -ErrorAction SilentlyContinue
}
Write-Host 'Stopped relay / AstrBot / SnowLuma / proactive (QQ left running).'

if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'ame_voice')) {
    Set-Content -LiteralPath (Join-Path $PSScriptRoot 'ame_voice\exit.flag') -Value 'stop' -Encoding ASCII
}

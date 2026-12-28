<#
Show the current state of the QQ dual-model bot stack.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot

function Get-PortState([int]$Port) {
    $c = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
    if ($c) {
        $pidValue = ($c | Select-Object -First 1).OwningProcess
        return "UP pid=$pidValue"
    }
    return 'DOWN'
}

Write-Host ("relay 6198   : " + (Get-PortState 6198))
Write-Host ("astrbot 6185 : " + (Get-PortState 6185))
Write-Host ("onebot 6199  : " + (Get-PortState 6199))
Write-Host ("snowluma 5099: " + (Get-PortState 5099))
$proactivePidFile = Join-Path $root 'logs\proactive.pid'
if (Test-Path $proactivePidFile) {
    $pidText = (Get-Content $proactivePidFile -Encoding UTF8 -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($pidText -match '^\d+$' -and (Get-Process -Id ([int]$pidText) -ErrorAction SilentlyContinue)) {
        Write-Host ("proactive     : UP pid=$pidText")
    } else {
        Write-Host 'proactive     : DOWN'
    }
} else {
    Write-Host 'proactive     : DOWN'
}

try {
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:6198/health' -TimeoutSec 5
    Write-Host ("relay health : ok model={0} chat={1} diary={2}" -f $health.model, $health.thinking_model, $health.diary_model)
} catch {
    Write-Host 'relay health : unreachable'
}

$snowSecret = Join-Path $root 'secrets\snowluma_webui.txt'
if ((Get-PortState 5099) -ne 'DOWN' -and (Test-Path $snowSecret)) {
    try {
        $lines = Get-Content $snowSecret -Encoding UTF8
        $passLine = $lines | Where-Object { $_ -match '^password=' } | Select-Object -First 1
        $password = if ($passLine) { $passLine.Substring(9) } else { '' }
        $login = Invoke-RestMethod -Uri 'http://127.0.0.1:5099/api/login' -Method Post -ContentType 'application/json' `
            -Body (@{ password = $password } | ConvertTo-Json) -TimeoutSec 10
        $headers = @{ Authorization = "Bearer $($login.token)" }
        $stats = Invoke-RestMethod -Uri 'http://127.0.0.1:5099/api/connections' -Headers $headers -TimeoutSec 10
        foreach ($c in $stats.list) {
            $a = ($c.adapters | Where-Object { $_.name -eq 'astrbot' } | Select-Object -First 1)
            Write-Host ("snowluma      : uin={0} nickname={1} astrbot-ws={2}" -f $c.uin, $c.nickname, ($(if ($a) { $a.status } else { 'missing' })))
        }
    } catch {
        Write-Host "snowluma      : check failed: $($_.Exception.Message)"
    }
}

$log = Join-Path $root 'logs\astrbot.out.log'
if (Test-Path $log) {
    $connected = Select-String -Path $log -Pattern 'aiocqhttp\(OneBot v11\)' -Encoding UTF8 -ErrorAction SilentlyContinue | Select-Object -Last 1
    if ($connected) { Write-Host ("astrbot log   : " + $connected.Line) } else { Write-Host 'astrbot log   : no aiocqhttp connection line found yet' }
}

$relayLog = Join-Path $root 'logs\relay.log'
if (Test-Path $relayLog) {
    $last = Get-Content $relayLog -Tail 1 -Encoding UTF8 -ErrorAction SilentlyContinue
    if ($last) { Write-Host ("relay last    : " + $last) }
}

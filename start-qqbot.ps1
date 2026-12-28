<#
Start the QQ dual-model bot stack (relay + AstrBot + SnowLuma) idempotently.
Run:
  powershell -NoProfile -ExecutionPolicy Bypass -File .\start-qqbot.ps1
#>
[CmdletBinding()]
param([switch]$LegacyStack)
if (-not $LegacyStack) {
    $py = Join-Path $PSScriptRoot 'relay\.venv\Scripts\pythonw.exe'
    if (-not (Test-Path -LiteralPath $py)) {throw 'Install the relay environment first.'}
    Start-Process -FilePath $py -ArgumentList @('-X', 'utf8', 'start-tang.pyw') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
    return
}
$localSettings = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'settings.local.json') -Encoding utf8 -Raw | ConvertFrom-Json

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
$logDir = Join-Path $root 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }

function Test-Port([int]$Port) {
    $c = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $c.BeginConnect('127.0.0.1', $Port, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne(800)) { return $false }
        $c.EndConnect($iar)
        return $true
    } catch {
        return $false
    } finally {
        $c.Dispose()
    }
}

function Wait-Port([int]$Port, [int]$Seconds = 40) {
    for ($i = 0; $i -lt $Seconds; $i++) {
        if (Test-Port $Port) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Start-Hidden([string]$File, [string]$Arguments, [string]$WorkingDir, [string]$OutLog, [string]$ErrLog) {
    return Start-Process -FilePath $File -ArgumentList $Arguments -WorkingDirectory $WorkingDir `
        -WindowStyle Hidden -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog -PassThru
}

# 1. NTQQ (must be running before SnowLuma starts so hookAutoLoad can find it)
$qqExe = $localSettings.qq_exe
if (-not (Get-Process -Name QQ -ErrorAction SilentlyContinue)) {
    if (Test-Path $qqExe) {
        Start-Process -FilePath $qqExe
        Write-Host '[qq] launched; waiting 10s for auto login...'
        Start-Sleep -Seconds 10
    } else {
        Write-Host "[qq] $qqExe not found"
    }
} else {
    Write-Host '[qq] already running'
}

# 2. Local dual-model relay, 127.0.0.1:6198
if (Test-Port 6198) {
    Write-Host '[relay] already running on 6198'
} else {
    $py = Join-Path $root 'relay\.venv\Scripts\python.exe'
    $p = Start-Hidden $py (Join-Path $root 'relay\relay.py') (Join-Path $root 'relay') `
        (Join-Path $logDir 'relay.out.log') (Join-Path $logDir 'relay.err.log')
    if (Wait-Port 6198 20) {
        Write-Host "[relay] started pid=$($p.Id) http://127.0.0.1:6198/v1"
    } else {
        Write-Host '[relay] FAILED to start, check logs\relay.err.log'
    }
}

# 3. AstrBot, WebUI 127.0.0.1:6185, reverse WS 127.0.0.1:6199
if (Test-Port 6185) {
    Write-Host '[astrbot] already running on 6185'
} else {
    $env:PYTHONUTF8 = '1'
    $env:PYTHONIOENCODING = 'utf-8'
    $cli = Join-Path $env:USERPROFILE '.local\bin\astrbot.exe'
    if (-not (Test-Path $cli)) {
        $cli = 'astrbot.exe'
    }
    $p = Start-Hidden $cli 'run' (Join-Path $root 'astrbot') `
        (Join-Path $logDir 'astrbot.out.log') (Join-Path $logDir 'astrbot.err.log')
    if (Wait-Port 6185 40) {
        Write-Host "[astrbot] started pid=$($p.Id) http://127.0.0.1:6185"
    } else {
        Write-Host '[astrbot] FAILED to start, check logs\astrbot.out.log and logs\astrbot.err.log'
    }
}
if (-not (Test-Port 6199)) {
    Write-Host '[astrbot] reverse WS port 6199 is not listening yet; check AstrBot log'
}

# 4. SnowLuma, WebUI 127.0.0.1:5099
if (Test-Port 5099) {
    Write-Host '[snowluma] already running on 5099'
} else {
    $node = Join-Path $root 'snowluma\node.exe'
    $p = Start-Hidden $node './index.mjs' (Join-Path $root 'snowluma') `
        (Join-Path $logDir 'snowluma.out.log') (Join-Path $logDir 'snowluma.err.log')
    if (Wait-Port 5099 30) {
        Write-Host "[snowluma] started pid=$($p.Id) http://127.0.0.1:5099"
    } else {
        Write-Host '[snowluma] FAILED to start, check logs\snowluma.out.log'
    }
}

# 4. Make sure the logged-in QQ process is hooked by SnowLuma
$snowSecret = Join-Path $root 'secrets\snowluma_webui.txt'
if ((Test-Port 5099) -and (Test-Path $snowSecret)) {
    try {
        $lines = Get-Content $snowSecret -Encoding UTF8
        $passLine = $lines | Where-Object { $_ -match '^password=' } | Select-Object -First 1
        $password = if ($passLine) { $passLine.Substring(9) } else { '' }
        $base = 'http://127.0.0.1:5099'
        $login = Invoke-RestMethod -Uri "$base/api/login" -Method Post -ContentType 'application/json' `
            -Body (@{ password = $password } | ConvertTo-Json) -TimeoutSec 15
        $headers = @{ Authorization = "Bearer $($login.token)" }
        $procs = (Invoke-RestMethod -Uri "$base/api/processes" -Headers $headers -TimeoutSec 15).list
        $qqProcs = @($procs | Where-Object { $_.name -eq 'QQ.exe' })
        $online = @($procs | Where-Object { $_.loggedIn -eq $true -and $_.uin -ne '0' })
        if (-not $online) {
            foreach ($p in ($qqProcs | Where-Object { -not $_.injected })) {
                try {
                    Invoke-RestMethod -Uri "$base/api/processes/$($p.pid)/load" -Method Post -Headers $headers `
                        -ContentType 'application/json' -Body '{}' -TimeoutSec 20 | Out-Null
                } catch { }
            }
            Start-Sleep -Seconds 4
            foreach ($p in $qqProcs) {
                try {
                    Invoke-RestMethod -Uri "$base/api/processes/$($p.pid)/refresh" -Method Post -Headers $headers `
                        -ContentType 'application/json' -Body '{}' -TimeoutSec 20 | Out-Null
                } catch { }
            }
            Start-Sleep -Seconds 2
            $accounts = Invoke-RestMethod -Uri "$base/api/qq-list" -Headers $headers -TimeoutSec 15
            $online = @($accounts.list)
        }
        if ($online.Count -gt 0) {
            foreach ($a in $online) {
                Write-Host "[snowluma] QQ online: $($a.uin) $($a.nickname)"
            }
        } else {
            Write-Host '[snowluma] no QQ account is logged in yet. Open desktop QQ and log in the configured bot, then run this script again.'
        }
        try {
            $conns = (Invoke-RestMethod -Uri "$base/api/connections" -Headers $headers -TimeoutSec 15).list
            foreach ($c in $conns) {
                $a = ($c.adapters | Where-Object { $_.name -eq 'astrbot' } | Select-Object -First 1)
                if ($a) { Write-Host "[snowluma] uin=$($c.uin) astrbot-ws=$($a.status) $($a.detail)" }
            }
        } catch { }
    } catch {
        Write-Host "[snowluma] hook check failed: $($_.Exception.Message)"
    }
}

# 5. Proactive scheduler (AstrBot IM API + relay)
$proactiveScript = Join-Path $root 'proactive\proactive.py'
if ((Test-Path $proactiveScript) -and (Get-Content -LiteralPath (Join-Path $root 'proactive\config.json') -Raw -Encoding utf8 | ConvertFrom-Json).enabled) {
    $proactivePidFile = Join-Path $logDir 'proactive.pid'
    $proactiveRunning = $false
    if (Test-Path $proactivePidFile) {
        $pidText = (Get-Content $proactivePidFile -Encoding UTF8 -ErrorAction SilentlyContinue | Select-Object -First 1)
        if ($pidText -match '^\d+$') {
            $proactiveProc = Get-Process -Id ([int]$pidText) -ErrorAction SilentlyContinue
            if ($proactiveProc) { $proactiveRunning = $true; Write-Host "[proactive] already running pid=$($proactiveProc.Id)" }
        }
    }
    if (-not $proactiveRunning) {
        $py = Join-Path $root 'relay\.venv\Scripts\python.exe'
        $p = Start-Hidden $py $proactiveScript (Join-Path $root 'proactive') `
            (Join-Path $logDir 'proactive.out.log') (Join-Path $logDir 'proactive.err.log')
        Start-Sleep -Seconds 2
        Write-Host "[proactive] started pid=$($p.Id)"
    }
} else {
    Write-Host "[proactive] $proactiveScript not found"
}

Write-Host ''
Write-Host '[summary]'
foreach ($item in @(
        @{ Name = 'relay'; Port = 6198; Url = 'http://127.0.0.1:6198/health' },
        @{ Name = 'astrbot'; Port = 6185; Url = 'http://127.0.0.1:6185' },
        @{ Name = 'snowluma'; Port = 5099; Url = 'http://127.0.0.1:5099' }
    )) {
    $state = if (Test-Port $item.Port) { 'UP' } else { 'DOWN' }
    Write-Host ("{0,-9} {1,-4} {2}" -f $item.Name, $state, $item.Url)
}

if (-not $localSettings.phone_enabled) {return}
# Optional voice stack.
$ameDir = Join-Path $root 'ame_voice'
if (Test-Path -LiteralPath (Join-Path $ameDir 'calls.py')) {
    $ameExit = Join-Path $ameDir 'exit.flag'
    if (Test-Path -LiteralPath $ameExit) { Remove-Item -LiteralPath $ameExit }
    Start-Process -WindowStyle Hidden -WorkingDirectory $ameDir -FilePath (Join-Path $ameDir '.venv\Scripts\pythonw.exe') -ArgumentList '-X utf8 calls.py'
}

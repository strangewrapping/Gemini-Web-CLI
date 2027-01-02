param(
    [switch]$Force,
    [string]$ExcludePids = ""
)

$ErrorActionPreference = "SilentlyContinue"
$Root = Split-Path -Parent $PSScriptRoot
$ConfigPath = Join-Path $Root "config.json"
$PidFile = Join-Path $Root "logs\bridge.pid"

if (-not $Force) {
    $excludeSet = @{}
    foreach ($tok in ($ExcludePids -split '[,\s]+' | Where-Object { $_ -match '^\d+$' })) {
        $excludeSet[[int]$tok] = $true
    }
    $activeCliPids = @()
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='python3.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
        $pidNum = [int]$_.ProcessId
        $cmdLine = [string]$_.CommandLine
        if (-not $excludeSet.ContainsKey($pidNum) -and $cmdLine -match '(^|\s)-m\s+bridge\.cli(\s|$)') {
            $activeCliPids += $pidNum
        }
    }
    if ($activeCliPids.Count -gt 0) {
        Write-Host "[Bridge] Skipped stopping daemon: active bridge.cli process(es) still running (PID: $($activeCliPids -join ', ')). Pass -Force to stop anyway." -ForegroundColor Yellow
        exit 0
    }
}

$bridgePort = 18765
if (Test-Path $ConfigPath) {
    try {
        $cfg = Get-Content -Raw -Encoding UTF8 $ConfigPath | ConvertFrom-Json
        if ($cfg.port) { $bridgePort = [int]$cfg.port }
    } catch {}
}

$stopped = @()

if (Test-Path $PidFile) {
    $pidText = (Get-Content -Raw $PidFile).Trim()
    if ($pidText -match '^\d+$') {
        $targetPid = [int]$pidText
        $p = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
        if ($p -and $p.ProcessName -like "python*") {
            Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
            $stopped += $targetPid
        }
    }
    Remove-Item -Force $PidFile -ErrorAction SilentlyContinue
}

# Also check if any python process running bridge.server is still listening on bridgePort
$conns = Get-NetTCPConnection -LocalAddress "127.0.0.1" -LocalPort $bridgePort -State Listen -ErrorAction SilentlyContinue
foreach ($c in $conns) {
    $owPid = $c.OwningProcess
    if ($stopped -contains $owPid) { continue }
    $cim = Get-CimInstance Win32_Process -Filter "ProcessId=$owPid" -ErrorAction SilentlyContinue
    $cmd = if ($cim -and $cim.CommandLine) { [string]$cim.CommandLine } else { "" }
    $exe = if ($cim -and $cim.ExecutablePath) { [string]$cim.ExecutablePath } else { "" }
    if ($cmd -like "*bridge.server*" -or $exe.ToLower().StartsWith($Root.ToLower())) {
        Stop-Process -Id $owPid -Force -ErrorAction SilentlyContinue
        $stopped += $owPid
    }
}

if ($stopped.Count -gt 0) {
    Write-Host "[Bridge] Stopped bridge daemon PID(s): $($stopped -join ', ')" -ForegroundColor Yellow
} else {
    Write-Host "[Bridge] No running bridge daemon found on 127.0.0.1:$bridgePort." -ForegroundColor Gray
}

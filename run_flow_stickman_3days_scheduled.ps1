$ErrorActionPreference = 'Continue'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$logDir = Join-Path $root 'lotes_flow\stickman_3dias'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'stickman_3days_task.log'

$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Add-Content -Path $logFile -Value "`n================ [$stamp] INICIO FLOW STICKMAN 7s (CADA 3 DIAS) ================" -Encoding UTF8

$pythonExe = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $pythonExe) {
    $pythonExe = 'C:\Python313\python.exe'
}

& $pythonExe "$root\flow_daily_factory.py" --output-subdir stickman_3dias run-today --channel all --model veo-lite --scene1-duration 7.0 --hook-style stickman_viral --max-credits 25 2>&1 | Out-File -FilePath $logFile -Append -Encoding UTF8

$code = $LASTEXITCODE
$endStamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Add-Content -Path $logFile -Value "================ [$endStamp] FIN (exit=$code) ================" -Encoding UTF8
exit $code

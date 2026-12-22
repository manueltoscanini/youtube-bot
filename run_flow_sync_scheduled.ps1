$ErrorActionPreference = 'Continue'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$logDir = Join-Path $root 'lotes_flow'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'sync_azure_task.log'

$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Add-Content -Path $logFile -Value "`n================ [$stamp] INICIO SYNC AZURE FLOW HOOKS ================" -Encoding UTF8

$pythonExe = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $pythonExe) {
    $pythonExe = 'C:\Python313\python.exe'
}

& $pythonExe "$root\flow_hook_bot.py" sync-azure `
    --channel all `
    --per-channel 1 `
    --model veo-lite `
    --max-credits 20 `
    --scene1-duration 7.0 2>&1 | Out-File -FilePath $logFile -Append -Encoding UTF8

$code = $LASTEXITCODE
$endStamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Add-Content -Path $logFile -Value "================ [$endStamp] FIN (exit=$code) ================" -Encoding UTF8
exit $code

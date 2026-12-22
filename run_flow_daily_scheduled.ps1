$ErrorActionPreference = 'Continue'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$logDir = Join-Path $root 'lotes_flow\mensual'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'daily_factory_task.log'

$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Add-Content -Path $logFile -Value "`n================ [$stamp] CHECK FABRICA DIARIA FLOW 5s ================" -Encoding UTF8

$pythonExe = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $pythonExe) {
    $pythonExe = 'C:\Python313\python.exe'
}

& $pythonExe "$root\flow_daily_factory.py" run-today --channel all --model veo-lite --scene1-duration 5.0 --hook-style cinematic --max-credits 20 2>&1 | Out-File -FilePath $logFile -Append -Encoding UTF8

$code = $LASTEXITCODE
$endStamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
Add-Content -Path $logFile -Value "================ [$endStamp] FIN (exit=$code) ================" -Encoding UTF8

# Si se acumularon 90+ videos pendientes (30 por canal) y no se aviso en los ultimos 3 dias, mostrar recordatorio
try {
    $reminderStamp = Join-Path $logDir 'last_reminder.txt'
    $shouldRemind = $true
    if (Test-Path $reminderStamp) {
        $lastDate = [datetime]::Parse((Get-Content $reminderStamp -Raw).Trim())
        if (((Get-Date) - $lastDate).TotalDays -lt 3) { $shouldRemind = $false }
    }
    if ($shouldRemind) {
        $pending = 0
        Get-ChildItem -Path $logDir -Directory -ErrorAction SilentlyContinue | ForEach-Object {
            foreach ($ch in @('cosmobite', 'mythosbite', 'cryptobite')) {
                $mf = Join-Path $_.FullName "$ch\manifest.json"
                if (Test-Path $mf) {
                    $rows = Get-Content $mf -Raw -Encoding UTF8 | ConvertFrom-Json
                    if ($rows -isnot [System.Array]) { $rows = @($rows) }
                    $pending += @($rows | Where-Object { -not $_.uploaded }).Count
                }
            }
        }
        if ($pending -ge 90) {
            Set-Content -Path $reminderStamp -Value (Get-Date -Format 'o') -Encoding UTF8
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$root\recordatorio_subida_mensual.ps1"
        }
    }
} catch {}

exit $code

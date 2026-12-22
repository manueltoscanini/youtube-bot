$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$mensualDir = Join-Path $root 'lotes_flow\mensual'
if (-not (Test-Path $mensualDir)) { exit 0 }

$pendingTotal = 0
$lines = @()
Get-ChildItem -Path $mensualDir -Directory | Sort-Object Name | ForEach-Object {
    $monthName = $_.Name
    $monthCount = 0
    $chParts = @()
    foreach ($ch in @('cosmobite', 'mythosbite', 'cryptobite')) {
        $manifest = Join-Path $_.FullName "$ch\manifest.json"
        if (Test-Path $manifest) {
            try {
                $rows = Get-Content $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($rows -isnot [System.Array]) { $rows = @($rows) }
                $pend = @($rows | Where-Object { -not $_.uploaded }).Count
                if ($pend -gt 0) {
                    $monthCount += $pend
                    $chParts += "${ch}: $pend"
                }
            } catch {}
        }
    }
    if ($monthCount -gt 0) {
        $pendingTotal += $monthCount
        $lines += "Mes $monthName -> $monthCount videos (" + ($chParts -join ', ') + ")"
    }
}

if ($pendingTotal -eq 0) { exit 0 }

$msg = "Recordatorio mensual de YouTube Bot (Google Flow 5s):`n`n" +
       ($lines -join "`n") +
       "`n`nTotal listos para subir: $pendingTotal videos.`n`n" +
       "Queres abrir ahora el asistente 'subir_mensual_flow.bat' para revisar y programar 1 por dia en cada canal?"

Add-Type -AssemblyName System.Windows.Forms
$result = [System.Windows.Forms.MessageBox]::Show(
    $msg,
    'YouTube Bot - Subir lote mensual Flow 5s',
    [System.Windows.Forms.MessageBoxButtons]::YesNo,
    [System.Windows.Forms.MessageBoxIcon]::Information
)

if ($result -eq [System.Windows.Forms.DialogResult]::Yes) {
    Start-Process -FilePath (Join-Path $root 'subir_mensual_flow.bat') -WorkingDirectory $root
}

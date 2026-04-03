# Free API port then run start-api.ps1 (run from this folder: .\restart-api.ps1)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$port = if ($env:API_PORT) { [int]$env:API_PORT } else { 18080 }

Write-Host ""
Write-Host "  Stopping listeners on port $port..." -ForegroundColor Yellow

try {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
        $owningPid = $c.OwningProcess
        try {
            $p = Get-Process -Id $owningPid -ErrorAction SilentlyContinue
            $name = if ($p) { $p.ProcessName } else { "?" }
            Write-Host "  Stop PID $owningPid ($name)" -ForegroundColor DarkGray
            Stop-Process -Id $owningPid -Force -ErrorAction Stop
        } catch {
            Write-Host "  Could not stop PID $owningPid (try Task Manager or run as Admin)." -ForegroundColor Red
        }
    }
} catch {
    Write-Host "  (Get-NetTCPConnection failed - close uvicorn windows manually)" -ForegroundColor DarkYellow
}

Start-Sleep -Seconds 1
Write-Host ""

$startScript = Join-Path $PSScriptRoot "start-api.ps1"
& $startScript

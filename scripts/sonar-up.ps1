# Start SonarQube (Docker profile) and wait until it is UP.
# Usage (from repo root):
#   .\scripts\sonar-up.ps1

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

Write-Host "Starting SonarQube (profile: sonar)..." -ForegroundColor Cyan
docker compose --profile sonar up -d sonarqube-db sonarqube

Write-Host "Waiting for SonarQube to become UP (first boot can take 1-3 minutes)..." -ForegroundColor DarkYellow
$deadline = (Get-Date).AddMinutes(5)
do {
    try {
        $json = curl.exe -fsS "http://127.0.0.1:9000/api/system/status" 2>$null
        if ($json -match '"status"\s*:\s*"UP"') {
            Write-Host "SonarQube is UP: http://127.0.0.1:9000" -ForegroundColor Green
            Write-Host "Login: admin / admin  (you will be asked to change the password once)" -ForegroundColor Gray
            exit 0
        }
        Write-Host "  status not UP yet: $json"
    } catch {
        Write-Host "  not ready yet..."
    }
    Start-Sleep -Seconds 5
} while ((Get-Date) -lt $deadline)

Write-Host "Timed out waiting for SonarQube. Check: docker compose --profile sonar logs sonarqube" -ForegroundColor Red
exit 1

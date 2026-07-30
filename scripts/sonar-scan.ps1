# Run pytest coverage + SonarScanner against local SonarQube.
# Prerequisites:
#   1. .\scripts\sonar-up.ps1
#   2. Open http://127.0.0.1:9000  (admin/admin -> change password)
#   3. My Account -> Security -> Generate Tokens -> copy token
#   4. $env:SONAR_TOKEN = "squ_..."
#
# Usage (from repo root):
#   .\scripts\sonar-scan.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

if (-not $env:SONAR_TOKEN) {
    Write-Host "Set SONAR_TOKEN first, e.g.:" -ForegroundColor Yellow
    Write-Host '  $env:SONAR_TOKEN = "squ_your_token_here"' -ForegroundColor Gray
    exit 1
}

Write-Host "Ensuring Postgres (app db) is running..." -ForegroundColor Cyan
docker compose up -d db | Out-Null

Write-Host "Running pytest + coverage.xml..." -ForegroundColor Cyan
Push-Location (Join-Path $root "backend")
try {
    $pytest = Join-Path (Get-Location) ".venv\Scripts\pytest.exe"
    if (-not (Test-Path $pytest)) {
        Write-Host "Missing backend\.venv - create it and pip install -r requirements.txt" -ForegroundColor Red
        exit 1
    }
    & $pytest --cov=app --cov-report=xml:coverage.xml --cov-report=term-missing --cov-fail-under=0
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    # Make coverage paths match sonar.sources (backend/app/...)
    $covPath = Join-Path (Get-Location) "coverage.xml"
    $cov = Get-Content $covPath -Raw
    $cov = $cov -replace 'filename="app/', 'filename="backend/app/'
    Set-Content -Path $covPath -Value $cov -NoNewline
}
finally {
    Pop-Location
}

$projectName = (docker compose config --format json | ConvertFrom-Json).name
if (-not $projectName) { $projectName = "client-feedback-automation" }
$network = "${projectName}_default"

Write-Host "Running SonarScanner (network: $network)..." -ForegroundColor Cyan
docker run --rm `
  --network $network `
  -e "SONAR_HOST_URL=http://sonarqube:9000" `
  -e "SONAR_TOKEN=$env:SONAR_TOKEN" `
  -v "${root}:/usr/src" `
  sonarsource/sonar-scanner-cli

if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ""
Write-Host "Done. Open the project dashboard:" -ForegroundColor Green
Write-Host "  http://127.0.0.1:9000/dashboard?id=client-feedback-automation" -ForegroundColor Green

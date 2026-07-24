# Démarre l'API avec DATABASE_URL défini dans backend/.env (PostgreSQL par défaut).
# WinError 10013 : Windows bloque parfois l'écoute — ce script évite --reload par défaut et écoute sur 0.0.0.0.
# Si une fenêtre pare-feu s'ouvre : autorise Python sur les réseaux privés.
#
# Variables optionnelles :
#   $env:API_PORT = "18080"     (port)
#   $env:API_RELOAD = "1"       (rechargement auto du code — peut provoquer 10013 sur certaines machines)
#   $env:API_HOST = "127.0.0.1" (par défaut : 0.0.0.0)
#
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".\.venv\Scripts\uvicorn.exe")) {
    Write-Host "Environnement Python manquant. Lance d'abord :" -ForegroundColor Yellow
    Write-Host "  python -m venv .venv" -ForegroundColor Gray
    Write-Host "  .\.venv\Scripts\pip install -r requirements.txt" -ForegroundColor Gray
    exit 1
}

$port = if ($env:API_PORT) { $env:API_PORT } else { "18080" }
$listenHost = if ($env:API_HOST) { $env:API_HOST } else { "0.0.0.0" }

$reloadArgs = @()
if ($env:API_RELOAD -eq "1") {
    $reloadArgs = @("--reload")
    Write-Host "  Mode reload activé (API_RELOAD=1)" -ForegroundColor DarkYellow
}

Write-Host ""
Write-Host "  API : http://127.0.0.1:$port/docs" -ForegroundColor Green
Write-Host "  Dossier code : $PSScriptRoot" -ForegroundColor DarkGray
Write-Host "  Base : DATABASE_URL de backend/.env (PostgreSQL Docker par défaut)" -ForegroundColor DarkGray
Write-Host "  Test : http://127.0.0.1:$port/health/debug-path (doit pointer vers ce dossier)" -ForegroundColor DarkGray
Write-Host "  (Ctrl+C pour arrêter)" -ForegroundColor DarkGray
Write-Host ""

& .\.venv\Scripts\uvicorn.exe @reloadArgs app.main:app --host $listenHost --port $port

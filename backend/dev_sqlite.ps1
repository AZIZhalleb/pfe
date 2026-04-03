# API en local sans Docker (SQLite : backend/dev.db)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:DATABASE_URL = "sqlite:///./dev.db"
$port = if ($env:API_PORT) { $env:API_PORT } else { "18080" }
& .\.venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port $port

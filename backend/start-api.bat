@echo off
REM Double-clique sur ce fichier OU lance-le depuis cmd — pas besoin de copier-coller le terminal.
cd /d "%~dp0"
if not defined API_PORT set API_PORT=18080
echo.
echo   API : http://127.0.0.1:%API_PORT%/docs
echo   Base : DATABASE_URL de backend\.env (PostgreSQL Docker par defaut)
echo   Test : http://127.0.0.1:%API_PORT%/health/debug-path
echo   Laisse cette fenetre ouverte. Ctrl+C pour arreter.
echo   (Port : variable API_PORT, defaut 18080 — aligner frontend/.env VITE_API_URL)
echo.
".venv\Scripts\uvicorn.exe" app.main:app --host 0.0.0.0 --port %API_PORT%
if errorlevel 1 pause

# Client Feedback Automation

## CI (GitHub Actions)

On push/PR, GitHub Actions runs:

1. **Backend tests** — PostgreSQL service + `pytest` with the 60% coverage gate
2. **Frontend build** — `npm ci` + `npm run build`
3. **Docker images** — build API + frontend images (no push)

Workflow file: `.github/workflows/ci.yml`

## Full stack with Docker Compose

From the repository root:

```powershell
docker compose up -d --build
docker compose ps
```

Then open:

- Frontend: http://127.0.0.1:5173
- API docs: http://127.0.0.1:18080/docs
- API health: http://127.0.0.1:18080/health

Stop everything:

```powershell
docker compose down
```

Note: Facebook Selenium scraping still needs Chrome on your Windows host (`backend\start-api.ps1`). The API container is for the REST API + Postgres + UI demo.

## PostgreSQL only (local API on Windows)

The application uses PostgreSQL by default. Start only the database:

```powershell
docker compose up -d db
docker compose ps
```

The default development connection is:

```text
postgresql://feedback:feedback@localhost:5432/client_feedback
```

To change the Docker database credentials, create a root `.env` file:

```text
POSTGRES_USER=feedback
POSTGRES_PASSWORD=choose-a-local-password
POSTGRES_DB=client_feedback
POSTGRES_PORT=5432
```

Set the matching `DATABASE_URL` in `backend/.env`, then start the API:

```powershell
cd backend
.\start-api.ps1
```

Check the connection at `http://127.0.0.1:18080/health/db`.

## Migrate existing SQLite data

After PostgreSQL is running, migrate the existing local SQLite database once:

```powershell
cd backend
.\.venv\Scripts\python.exe scripts/migrate_sqlite_to_postgres.py
```

The migration copies feedback, workflow history, and Facebook watch alerts. It is safe to run again: existing destination IDs are skipped.

## Backend tests

Keep Docker PostgreSQL running, then run the isolated test suite:

```powershell
cd backend
.\.venv\Scripts\pytest.exe --cov=app --cov-report=term-missing
```

Tests create and clean a separate `client_feedback_test` database. They never use
or truncate the application database `client_feedback`.

The current suite contains 80 backend tests covering business rules, mocked
external services, scraper helpers, feedback APIs, CSV import, and Facebook
watch-alert management. The testable backend coverage baseline is 60%; the
Selenium/Chrome browser-integration adapters are excluded from this unit-test
gate and should be validated separately with manual browser checks.

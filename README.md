# Client Feedback Automation

## CI (GitHub Actions)

On push/PR, GitHub Actions runs:

1. **Backend tests** — PostgreSQL service + `pytest` with the 60% coverage gate
2. **Frontend build** — `npm ci` + `npm run build`
3. **Docker images** — build API + frontend images (no push)

Workflow file: `.github/workflows/ci.yml`

## CD (Render — free cloud)

Continuous Deployment uses [Render](https://render.com) + the Blueprint file `render.yaml`.

### One-time setup

1. Create a free account on https://render.com and sign in with GitHub.
2. Dashboard → **New** → **Blueprint**.
3. Select repo `AZIZhalleb/pfe`, branch **`devops`**.
4. Apply the Blueprint (`client-feedback-db`, `client-feedback-api`, `client-feedback-web`).
5. Wait for the first deploy (free web services can take a few minutes; they may sleep when idle).

Public URLs (default names):

- API: `https://client-feedback-api.onrender.com/docs`
- Frontend: `https://client-feedback-web.onrender.com`

If Render assigns different hostnames, update `VITE_API_URL` on the static site to the real API URL and redeploy the frontend.

### Optional: deploy hooks from GitHub Actions

After CI succeeds on `devops`, workflow `.github/workflows/cd.yml` can call Render **Deploy Hooks**.

In each Render service → **Settings** → **Deploy Hook** → copy URL, then in GitHub → **Settings** → **Secrets and variables** → **Actions** add:

- `RENDER_DEPLOY_HOOK_API`
- `RENDER_DEPLOY_HOOK_WEB`

Even without these secrets, Render can still auto-deploy on every Git push when the Blueprint is connected.

### Limits on free Render

- Services sleep after inactivity (first request can be slow).
- Facebook Selenium scraping is **not** available in the cloud (needs local Chrome).
- Free Postgres plan availability depends on your Render account; create a paid/free DB in the UI if Blueprint DB creation fails.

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
- API metrics: http://127.0.0.1:18080/metrics
- Prometheus: http://127.0.0.1:9090
- Grafana: http://127.0.0.1:3000 (login `admin` / `admin`) — dashboard **Client Feedback API**

### Observability (Prometheus + Grafana)

Local Compose scrapes the API `/metrics` endpoint every 15s.

1. `docker compose up -d --build`
2. Call the API a few times (UI or `/docs`)
3. Open Grafana → **Dashboards** → **Client Feedback API**

Prometheus targets: http://127.0.0.1:9090/targets (job `client-feedback-api` should be **UP**).

This stack is for local demos; production on Render stays unchanged.

Stop everything:

```powershell
docker compose down
```

Note: Facebook Selenium scraping still needs Chrome on your Windows host (`backend\start-api.ps1`). The API container is for the REST API + Postgres + UI demo.

## Code quality (SonarQube)

SonarQube is optional and uses a Compose **profile** (not started by default — it is heavy).

```powershell
.\scripts\sonar-up.ps1
```

Then:

1. Open http://127.0.0.1:9000 → login `admin` / `admin` → set a new password  
2. **My Account → Security → Generate Tokens** → create a token  
3. In PowerShell:

```powershell
$env:SONAR_TOKEN = "squ_your_token_here"
.\scripts\sonar-scan.ps1
```

Dashboard: http://127.0.0.1:9000/dashboard?id=client-feedback-automation

Stop Sonar only:

```powershell
docker compose --profile sonar stop sonarqube sonarqube-db
```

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

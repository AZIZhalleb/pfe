import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import models  # noqa: F401 — enregistre les modèles ORM
from app.config import settings
from app.database import Base, SessionLocal, engine, get_db, migrate_feedbacks_columns, migrate_sqlite_schema
from app.routers import auth, chat, collect, feedbacks
from app.schemas import FacebookWatchScanIn
from app.deps_auth import get_current_user

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s:%(name)s:%(message)s",
)
logger = logging.getLogger(__name__)


def _run_scheduled_facebook_watch() -> None:
    source_url = settings.facebook_watch_source_url.strip()
    if not source_url:
        return
    keywords = [keyword.strip() for keyword in settings.facebook_watch_keywords.split(",") if keyword.strip()]
    db = SessionLocal()
    try:
        collect.watch_facebook_posts(FacebookWatchScanIn(source_url=source_url, keywords=keywords), db)
        logger.info("Veille Facebook automatique terminée pour %s", source_url)
    except Exception:
        logger.exception("Échec de la veille Facebook automatique")
    finally:
        db.close()


async def _facebook_watch_scheduler() -> None:
    interval_seconds = max(15, settings.facebook_watch_interval_minutes * 60)
    while True:
        await asyncio.sleep(interval_seconds)
        await asyncio.to_thread(_run_scheduled_facebook_watch)


def _warmup_facebook_chrome() -> None:
    """Démarre Chrome en arrière-plan pour que le bouton scrape ne paie pas le cold start."""
    try:
        from app.services.social_scrape import warmup_shared_chrome_driver

        ok = warmup_shared_chrome_driver(
            headless=settings.facebook_selenium_headless,
            chrome_user_data_dir=settings.facebook_selenium_chrome_user_data_dir,
            chromedriver_path=settings.facebook_selenium_chromedriver_path,
        )
        if ok:
            logger.info("Session Chrome Selenium préchauffée (scrapes suivants plus rapides).")
    except Exception:
        logger.warning("Préchauffage Chrome Selenium ignoré", exc_info=True)


def _init_database_with_retry(*, attempts: int = 12, delay_sec: float = 5.0) -> None:
    """Render DB DNS / readiness can lag right after create — retry before crashing."""
    last_error: Exception | None = None
    for attempt in range(1, max(1, attempts) + 1):
        try:
            Base.metadata.create_all(bind=engine)
            migrate_sqlite_schema(engine)
            migrate_feedbacks_columns(engine)
            if attempt > 1:
                logger.info("Database ready after %s attempt(s).", attempt)
            return
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Database not ready (attempt %s/%s): %s",
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                import time

                time.sleep(delay_sec)
    raise RuntimeError(f"Database unavailable after {attempts} attempts") from last_error


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(_init_database_with_retry)
    scheduler_task = None
    if settings.facebook_watch_scheduler_enabled and settings.facebook_watch_source_url.strip():
        scheduler_task = asyncio.create_task(_facebook_watch_scheduler())
        logger.info("Veille Facebook automatique activée toutes les %s minutes.", settings.facebook_watch_interval_minutes)
    # Chrome warmup only when a Selenium profile is configured (skip in Docker/CI).
    if settings.facebook_selenium_chrome_user_data_dir.strip():
        asyncio.create_task(asyncio.to_thread(_warmup_facebook_chrome))
    try:
        yield
    finally:
        if scheduler_task:
            scheduler_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await scheduler_task
        try:
            from app.services.social_scrape import shutdown_shared_chrome_driver

            shutdown_shared_chrome_driver()
        except Exception:
            pass


app = FastAPI(
    title="Client Feedback Automation",
    description="API MVP — retours clients, catégorisation, actions",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=settings.cors_allow_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(
    chat.router,
    prefix="/chat",
    tags=["chat"],
    dependencies=[Depends(get_current_user)],
)
app.include_router(
    feedbacks.router,
    prefix="/feedbacks",
    tags=["feedbacks"],
    dependencies=[Depends(get_current_user)],
)
app.include_router(
    collect.router,
    prefix="/collect",
    tags=["collect"],
    dependencies=[Depends(get_current_user)],
)

# Prometheus metrics at GET /metrics (scraped by local Prometheus)
Instrumentator(
    should_group_status_codes=True,
    should_ignore_untemplated=True,
    excluded_handlers=["/metrics"],
).instrument(app).expose(app, endpoint="/metrics", include_in_schema=True)


def _openai_status() -> dict:
    key = (settings.openai_api_key or "").strip()
    return {
        "openai_key_configured": bool(key),
        "use_openai_categorization": settings.use_openai_categorization,
        "use_ollama_categorization": settings.use_ollama_categorization,
        "use_ollama_chat": getattr(settings, "use_ollama_chat", True),
        "categorization_order": getattr(settings, "categorization_order", "openai_first"),
        "ollama_base_url": settings.ollama_base_url,
        "ollama_model": settings.ollama_model,
        "ollama_chat_model": (getattr(settings, "ollama_chat_model", None) or settings.ollama_model),
    }


@app.get("/health")
def health():
    """Santé + statut OpenAI. Si tu ne vois pas `build` et `openai_key_configured`, ce n’est pas ce code qui tourne."""
    return {
        "status": "ok",
        "build": "openai-health-v4-ollama",
        **_openai_status(),
    }


@app.get("/health/debug-path")
def health_debug_path():
    """Affiche quel fichier `main.py` Python charge réellement (utile si plusieurs copies du projet)."""
    return {"main_py": str(Path(__file__).resolve())}


@app.get("/health/db")
def health_db(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"database": "ok"}


@app.get("/health/config")
def health_config():
    """Alias utile pour les scripts ; préférer /health qui inclut déjà ces champs."""
    return _openai_status()


@app.get("/health/openai")
def health_openai():
    """Même contenu que /health/config (autre chemin si /health/config renvoie 404 chez toi)."""
    return _openai_status()


@app.get("/")
def root():
    return {
        "message": "Client Feedback API — voir /docs",
        "build": "openai-health-v4-ollama",
    }

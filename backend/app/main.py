from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import models  # noqa: F401 — enregistre les modèles ORM
from app.config import settings
from app.database import Base, engine, get_db, migrate_sqlite_schema
from app.routers import collect, feedbacks


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    migrate_sqlite_schema(engine)
    yield


app = FastAPI(
    title="Client Feedback Automation",
    description="API MVP — retours clients, catégorisation, actions",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(feedbacks.router, prefix="/feedbacks", tags=["feedbacks"])
app.include_router(collect.router, prefix="/collect", tags=["collect"])


def _openai_status() -> dict:
    key = (settings.openai_api_key or "").strip()
    return {
        "openai_key_configured": bool(key),
        "use_openai_categorization": settings.use_openai_categorization,
        "use_ollama_categorization": settings.use_ollama_categorization,
        "ollama_base_url": settings.ollama_base_url,
        "ollama_model": settings.ollama_model,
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

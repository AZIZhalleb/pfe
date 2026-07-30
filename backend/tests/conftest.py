"""Shared pytest fixtures using a database separate from the development data."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://feedback:feedback@localhost:5432/client_feedback_test",
)
test_url = make_url(TEST_DATABASE_URL)
if not test_url.drivername.startswith("postgresql"):
    raise RuntimeError("TEST_DATABASE_URL doit pointer vers une base PostgreSQL isolée.")
if test_url.database == "client_feedback":
    raise RuntimeError("Les tests refusent d'utiliser la base applicative client_feedback.")
if not test_url.database or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", test_url.database):
    raise RuntimeError("Le nom de la base de test PostgreSQL est invalide.")

# Must be set before importing application modules: app.database creates its
# SQLAlchemy engine at module import time.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["USE_OPENAI_CATEGORIZATION"] = "false"
os.environ["USE_OLLAMA_CATEGORIZATION"] = "false"
os.environ["FACEBOOK_WATCH_SCHEDULER_ENABLED"] = "false"
os.environ["FACEBOOK_WATCH_SOURCE_URL"] = ""


def _ensure_test_database() -> None:
    admin_url = test_url.set(database="postgres")
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": test_url.database},
            ).scalar()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{test_url.database}"'))
    finally:
        admin_engine.dispose()


_ensure_test_database()

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


def _truncate_tables() -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE TABLE workflow_logs, feedbacks, facebook_watch_alerts, users "
                "RESTART IDENTITY CASCADE"
            )
        )


@pytest.fixture(scope="session", autouse=True)
def test_schema() -> None:
    Base.metadata.create_all(bind=engine)
    yield
    _truncate_tables()


@pytest.fixture(autouse=True)
def isolated_database(test_schema) -> None:
    _truncate_tables()
    yield
    _truncate_tables()


@pytest.fixture
def db_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client():
    # The scheduler is disabled above; the normal lifespan remains useful to
    # validate application startup against the isolated test database.
    with TestClient(app) as test_client:
        register = test_client.post(
            "/auth/register",
            json={
                "email": "operateur@example.com",
                "password": "secret12",
                "full_name": "Operateur Test",
                "matricule": "OR-TEST-001",
            },
        )
        assert register.status_code == 201, register.text
        login = test_client.post(
            "/auth/login",
            json={"email": "operateur@example.com", "password": "secret12"},
        )
        assert login.status_code == 200, login.text
        token = login.json()["access_token"]
        test_client.headers.update({"Authorization": f"Bearer {token}"})
        yield test_client


@pytest.fixture
def anon_client():
    with TestClient(app) as test_client:
        yield test_client

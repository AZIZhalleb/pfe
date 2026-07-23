from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings


def _engine_args(url: str) -> dict:
    if url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    return {}


engine = create_engine(settings.database_url, pool_pre_ping=True, **_engine_args(settings.database_url))
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def migrate_sqlite_schema(engine) -> None:
    """Complète les colonnes manquantes sur une base SQLite déjà créée (create_all ne les ajoute pas)."""
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as conn:
        insp = inspect(conn)
        if not insp.has_table("feedbacks"):
            return
        cols = {c["name"] for c in insp.get_columns("feedbacks")}
        if "external_ref" not in cols:
            conn.execute(text("ALTER TABLE feedbacks ADD COLUMN external_ref VARCHAR(255)"))
        if "customer_email" not in cols:
            conn.execute(text("ALTER TABLE feedbacks ADD COLUMN customer_email VARCHAR(255)"))
        if "customer_phone" not in cols:
            conn.execute(text("ALTER TABLE feedbacks ADD COLUMN customer_phone VARCHAR(32)"))
        idx_names = {i["name"] for i in insp.get_indexes("feedbacks")}
        if "ix_feedbacks_external_ref" not in idx_names:
            conn.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS ix_feedbacks_external_ref ON feedbacks (external_ref)")
            )
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_feedbacks_customer_email ON feedbacks (customer_email)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_feedbacks_customer_phone ON feedbacks (customer_phone)"))


def migrate_feedbacks_columns(engine) -> None:
    """Ajoute des colonnes manquantes (SQLite, PostgreSQL, etc.)."""
    with engine.begin() as conn:
        insp = inspect(conn)
        if not insp.has_table("feedbacks"):
            return
        cols = {c["name"] for c in insp.get_columns("feedbacks")}
        if "categorization_source" not in cols:
            conn.execute(text("ALTER TABLE feedbacks ADD COLUMN categorization_source VARCHAR(32)"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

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
                text("CREATE INDEX IF NOT EXISTS ix_feedbacks_external_ref ON feedbacks (external_ref)")
            )
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_feedbacks_customer_email ON feedbacks (customer_email)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_feedbacks_customer_phone ON feedbacks (customer_phone)"))


def migrate_feedbacks_columns(engine) -> None:
    """Ajoute des colonnes manquantes et adapte l’unicité external_ref par propriétaire."""
    with engine.begin() as conn:
        insp = inspect(conn)
        if not insp.has_table("feedbacks"):
            return
        cols = {c["name"] for c in insp.get_columns("feedbacks")}
        if "categorization_source" not in cols:
            conn.execute(text("ALTER TABLE feedbacks ADD COLUMN categorization_source VARCHAR(32)"))
        if "owner_user_id" not in cols:
            conn.execute(text("ALTER TABLE feedbacks ADD COLUMN owner_user_id INTEGER"))
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_feedbacks_owner_user_id ON feedbacks (owner_user_id)")
        )

        # Remplacer l’ancien UNIQUE global sur external_ref par (owner_user_id, external_ref).
        dialect = engine.dialect.name
        idx_names = {i["name"] for i in insp.get_indexes("feedbacks")}
        if dialect == "postgresql":
            # Ancien unique=True SQLAlchemy → contrainte ou index unique.
            conn.execute(text("DROP INDEX IF EXISTS ix_feedbacks_external_ref"))
            conn.execute(
                text(
                    "ALTER TABLE feedbacks DROP CONSTRAINT IF EXISTS "
                    "feedbacks_external_ref_key"
                )
            )
            for uc in insp.get_unique_constraints("feedbacks"):
                cols = uc.get("column_names") or []
                name = uc.get("name")
                if name and cols == ["external_ref"]:
                    conn.execute(text(f'ALTER TABLE feedbacks DROP CONSTRAINT IF EXISTS "{name}"'))
        elif dialect == "sqlite" and "ix_feedbacks_external_ref" in idx_names:
            conn.execute(text("DROP INDEX IF EXISTS ix_feedbacks_external_ref"))

        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_feedbacks_external_ref ON feedbacks (external_ref)")
        )
        if dialect in ("postgresql", "sqlite"):
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_feedbacks_owner_external_ref "
                    "ON feedbacks (owner_user_id, external_ref)"
                )
            )


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

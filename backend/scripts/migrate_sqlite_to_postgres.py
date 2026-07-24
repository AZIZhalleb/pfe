"""Copy persisted local SQLite data to the PostgreSQL database configured in .env.

Usage (from backend):
    .\\.venv\\Scripts\\python.exe scripts/migrate_sqlite_to_postgres.py

The destination must be PostgreSQL. Existing destination IDs are skipped, so the
command can be safely re-run after an interrupted migration.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from sqlalchemy import create_engine, insert, select, text

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings
from app.database import Base
from app.models import FacebookWatchAlert, Feedback, WorkflowLog


DEFAULT_SOURCE_URL = f"sqlite:///{(BACKEND_DIR / 'dev.db').as_posix()}"
TABLES = (
    Feedback.__table__,
    WorkflowLog.__table__,
    FacebookWatchAlert.__table__,
)


def _copy_table(source_engine, target_engine, table) -> tuple[int, int]:
    with source_engine.connect() as source_conn:
        rows = [dict(row) for row in source_conn.execute(select(table)).mappings()]

    if not rows:
        return 0, 0

    with target_engine.begin() as target_conn:
        existing_ids = set(target_conn.execute(select(table.c.id)).scalars())
        pending = [row for row in rows if row["id"] not in existing_ids]
        if pending:
            target_conn.execute(insert(table), pending)
    return len(pending), len(rows) - len(pending)


def _sync_postgres_id_sequence(target_engine, table) -> None:
    """Advance the SERIAL/IDENTITY sequence after importing explicit SQLite IDs."""
    statement = text(
        f"""
        SELECT setval(
            pg_get_serial_sequence(:table_name, 'id'),
            COALESCE((SELECT MAX(id) FROM {table.name}), 1),
            true
        )
        """
    )
    with target_engine.begin() as target_conn:
        target_conn.execute(statement, {"table_name": table.name})


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Copy Client Feedback Automation SQLite data to PostgreSQL."
    )
    parser.add_argument(
        "--source-url",
        default=DEFAULT_SOURCE_URL,
        help=f"SQLite source URL (default: {DEFAULT_SOURCE_URL})",
    )
    parser.add_argument(
        "--target-url",
        default=settings.database_url,
        help="PostgreSQL destination URL (default: DATABASE_URL from backend/.env)",
    )
    args = parser.parse_args()

    if not args.source_url.startswith("sqlite"):
        raise SystemExit("La source doit être une URL SQLite.")
    if not args.target_url.startswith(("postgresql://", "postgresql+")):
        raise SystemExit(
            "La destination doit être PostgreSQL. Vérifiez DATABASE_URL dans backend/.env."
        )

    source_path = Path(args.source_url.removeprefix("sqlite:///"))
    if not source_path.exists():
        raise SystemExit(f"Base SQLite introuvable : {source_path}")

    source_engine = create_engine(args.source_url)
    target_engine = create_engine(args.target_url, pool_pre_ping=True)

    try:
        # Creates the current schema on a fresh PostgreSQL database.
        Base.metadata.create_all(bind=target_engine)
        total_inserted = 0
        total_skipped = 0
        for table in TABLES:
            inserted, skipped = _copy_table(source_engine, target_engine, table)
            _sync_postgres_id_sequence(target_engine, table)
            total_inserted += inserted
            total_skipped += skipped
            print(f"{table.name}: {inserted} copiée(s), {skipped} déjà présente(s)")
        print(
            "Migration terminée : "
            f"{total_inserted} ligne(s) copiée(s), {total_skipped} ignorée(s)."
        )
    finally:
        source_engine.dispose()
        target_engine.dispose()


if __name__ == "__main__":
    main()

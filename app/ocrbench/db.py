"""SQLite persistence layer.

Only metadata lives in the database. Images, model files and OCR payloads stay on
disk and are referenced by path, per the project requirements.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings
from .models import Base, SchemaMeta

_settings = get_settings()
_settings.ensure_dirs()

engine = create_engine(
    f"sqlite:///{_settings.db_path}",
    echo=False,
    future=True,
    connect_args={"check_same_thread": False, "timeout": 30},
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_connection, _record) -> None:  # noqa: ANN001
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)
    _apply_lightweight_migrations()
    from .config import SCHEMA_VERSION

    with SessionLocal() as session:
        row = session.get(SchemaMeta, "schema_version")
        if row is None:
            session.add(SchemaMeta(key="schema_version", value=str(SCHEMA_VERSION)))
            session.commit()
        elif int(row.value) < SCHEMA_VERSION:
            row.value = str(SCHEMA_VERSION)
            session.commit()


def _apply_lightweight_migrations() -> None:
    """Additive column migrations for SQLite.

    `create_all` never alters existing tables. Each entry is
    (table, column, DDL type). Only additive changes are allowed here; anything
    destructive must go through an explicit migration with a backup.
    """
    additions = [
        ("documents", "ocr_status", "VARCHAR(32) DEFAULT 'pending'"),
        ("documents", "ocr_engine", "VARCHAR(64)"),
        ("documents", "processing_error", "TEXT"),
        ("documents", "classification_score", "FLOAT"),
    ]
    with engine.begin() as connection:
        for table, column, sql_type in additions:
            table_exists = connection.exec_driver_sql(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not table_exists:
                continue
            existing = {
                row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
            }
            if column not in existing:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")


def get_session() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

"""SQLAlchemy 2.x database engine, session factory, and health check (Phase 21)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import HTTPException, Request, status
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker


def normalize_database_url(database_url: str) -> str:
    """Normalize PostgreSQL URLs to use psycopg 3 driver while preserving SQLite URLs."""
    if not isinstance(database_url, str) or not database_url.strip():
        raise ValueError("DATABASE_URL must be a non-empty string.")
    cleaned = database_url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def create_db_engine(database_url: str, echo: bool = False) -> Engine:
    """Create configured SQLAlchemy 2.x engine for Neon PostgreSQL or isolated SQLite tests."""
    normalized = normalize_database_url(database_url)

    if normalized.startswith("sqlite"):
        connect_args: dict[str, Any] = {"check_same_thread": False, "timeout": 15.0}
        engine = create_engine(normalized, echo=echo, future=True, connect_args=connect_args)

        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_conn: Any, _connection_record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

        return engine

    # Neon serverless PostgreSQL friendly pool settings (handles 5-min auto-suspend reconnects).
    return create_engine(
        normalized,
        echo=echo,
        future=True,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=5,
        max_overflow=5,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create SQLAlchemy 2.x Session factory bound to the given engine."""
    return sessionmaker(
        bind=engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


def check_db_health(engine: Engine) -> bool:
    """Execute lightweight SELECT 1 check to confirm database connectivity."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def get_db_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency yielding a database session or 503 if DB is unconfigured."""
    factory: sessionmaker[Session] | None = getattr(request.app.state, "db_session_factory", None)
    db_error: str | None = getattr(request.app.state, "db_error", None)
    if factory is None or db_error is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database service is unavailable.",
        )

    session = factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Standalone transactional context manager for CLI scripts and service helpers."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

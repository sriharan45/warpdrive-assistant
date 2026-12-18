"""Independent schema migration runner for per-employee tenant PostgreSQL/SQLite DBs (Phase 34)."""

from __future__ import annotations

from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.pool import NullPool

from backend.database import normalize_database_url
from backend.tenant_models import (
    TenantConversation,
    TenantFeedback,
    TenantMessage,
    TenantMessageCitation,
    TenantPermanentMemory,
    TenantPrivateConversationNote,
    TenantSchemaMigration,
    TenantTemporaryMemory,
)

LATEST_TENANT_SCHEMA_VERSION = "0004_tenant_local_permanent_memory"
TENANT_MIGRATION_VERSIONS: tuple[str, ...] = (
    "0001_tenant_initial",
    "0002_tenant_private_context",
    "0003_tenant_full_chat_history",
    "0004_tenant_local_permanent_memory",
)


def apply_tenant_migrations(database_url: str, *, engine: Engine | None = None) -> str:
    """Apply tenant-local migrations idempotently inside a dedicated employee database."""
    owns_engine = engine is None
    if engine is None:
        normalized = normalize_database_url(database_url)
        kwargs: dict = {"future": True}
        if normalized.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        else:
            kwargs["poolclass"] = NullPool
        target_engine = create_engine(normalized, **kwargs)
    else:
        target_engine = engine

    try:
        with target_engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))

            TenantSchemaMigration.__table__.create(conn, checkfirst=True)
            applied = set(
                conn.execute(select(TenantSchemaMigration.version)).scalars().all()
            )

            if "0001_tenant_initial" not in applied:
                TenantTemporaryMemory.__table__.create(conn, checkfirst=True)
                conn.execute(
                    TenantSchemaMigration.__table__.insert().values(version="0001_tenant_initial")
                )
                applied.add("0001_tenant_initial")

            if "0002_tenant_private_context" not in applied:
                TenantPrivateConversationNote.__table__.create(conn, checkfirst=True)
                conn.execute(
                    TenantSchemaMigration.__table__.insert().values(version="0002_tenant_private_context")
                )
                applied.add("0002_tenant_private_context")

            if "0003_tenant_full_chat_history" not in applied:
                TenantConversation.__table__.create(conn, checkfirst=True)
                TenantMessage.__table__.create(conn, checkfirst=True)
                TenantMessageCitation.__table__.create(conn, checkfirst=True)
                TenantFeedback.__table__.create(conn, checkfirst=True)
                conn.execute(
                    TenantSchemaMigration.__table__.insert().values(version="0003_tenant_full_chat_history")
                )
                applied.add("0003_tenant_full_chat_history")

            if "0004_tenant_local_permanent_memory" not in applied:
                TenantPermanentMemory.__table__.create(conn, checkfirst=True)
                conn.execute(
                    TenantSchemaMigration.__table__.insert().values(version="0004_tenant_local_permanent_memory")
                )
                applied.add("0004_tenant_local_permanent_memory")

        return LATEST_TENANT_SCHEMA_VERSION
    finally:
        if owns_engine:
            target_engine.dispose()


def get_tenant_schema_version(database_url: str, *, engine: Engine | None = None) -> str | None:
    """Return latest applied tenant migration version in a tenant database, or None."""
    owns_engine = engine is None
    if engine is None:
        normalized = normalize_database_url(database_url)
        kwargs: dict = {"future": True}
        if normalized.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        else:
            kwargs["poolclass"] = NullPool
        target_engine = create_engine(normalized, **kwargs)
    else:
        target_engine = engine

    try:
        with target_engine.connect() as conn:
            versions = list(
                conn.execute(
                    select(TenantSchemaMigration.version).order_by(TenantSchemaMigration.version.desc())
                )
                .scalars()
                .all()
            )
            return versions[0] if versions else None
    finally:
        if owns_engine:
            target_engine.dispose()

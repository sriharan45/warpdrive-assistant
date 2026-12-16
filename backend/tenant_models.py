"""Isolated SQLAlchemy models stored strictly inside each employee's dedicated tenant DB (Phase 34)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import CheckConstraint, DateTime, Index, MetaData, String, Text, Uuid, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from backend.models import JSONVariant, NAMING_CONVENTION, utcnow


class TenantBase(DeclarativeBase):
    """Separate declarative base for per-employee databases (zero FKs to control-plane tables)."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TenantSchemaMigration(TenantBase):
    """Tracks independent schema migrations inside each employee's tenant database."""

    __tablename__ = "tenant_schema_migrations"

    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )


class TenantTemporaryMemory(TenantBase):
    """Tenant-local short-term tasks, plans, events, and work progress (no cross-DB FKs)."""

    __tablename__ = "tenant_temporary_memories"
    __table_args__ = (
        CheckConstraint(
            "memory_type IN ('task', 'plan', 'work_progress', 'event')",
            name="tenant_temp_mem_type_valid",
        ),
        CheckConstraint(
            "status IN ('active', 'completed', 'cancelled')",
            name="tenant_temp_mem_status_valid",
        ),
        Index("ix_tenant_temp_mem_emp_status_expires", "employee_id", "status", "expires_at"),
        Index("ix_tenant_temp_mem_emp_created", "employee_id", "created_at"),
        Index("ix_tenant_temp_mem_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Immutable employee identifier metadata only; no FK to control-plane users table.
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), index=True, nullable=False)
    memory_content: Mapped[str] = mapped_column(Text, nullable=False)
    memory_type: Mapped[str] = mapped_column(String(32), nullable=False, default="task", server_default=text("'task'"))
    # Immutable conversation correlation metadata only; no FK to control-plane conversations table.
    source_conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        index=True,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active", server_default=text("'active'"))
    extra_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONVariant,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )


class TenantPrivateConversationNote(TenantBase):
    """Tenant-local private conversation context required for personal recall (no cross-DB FKs)."""

    __tablename__ = "tenant_private_conversation_notes"
    __table_args__ = (
        Index("ix_tenant_priv_notes_emp_conv_created", "employee_id", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), index=True, nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), index=True, nullable=True)
    note_content: Mapped[str] = mapped_column(Text, nullable=False)
    recorded_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

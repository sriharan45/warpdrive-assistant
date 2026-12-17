"""Isolated SQLAlchemy models stored strictly inside each employee's dedicated tenant DB (Phase 34)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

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


class TenantPermanentMemory(TenantBase):
    """Durable employee facts stored only in this employee's dedicated tenant database."""

    __tablename__ = "tenant_permanent_memories"
    __table_args__ = (
        CheckConstraint("length(trim(memory_content)) > 0", name="tenant_perm_mem_content_nonempty"),
        UniqueConstraint("employee_id", "profile_key", name="uq_tenant_perm_mem_employee_profile"),
        Index("ix_tenant_perm_mem_emp_updated", "employee_id", "updated_at"),
        Index("ix_tenant_perm_mem_emp_source", "employee_id", "source"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Redundant ownership marker is retained as defense-in-depth inside each isolated tenant DB.
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), index=True, nullable=False)
    memory_content: Mapped[str] = mapped_column(Text, nullable=False)
    # Stable categories (name, role, team, etc.) are upserted; NULL permits multiple general facts.
    profile_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="employee_chat", server_default=text("'employee_chat'"))
    source_conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    recorded_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now()
    )
    extra_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONVariant,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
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


class TenantConversation(TenantBase):
    """Employee conversation stored strictly in the employee's isolated tenant DB."""

    __tablename__ = "tenant_conversations"
    __table_args__ = (
        Index("ix_tenant_conversations_emp_del_upd", "employee_id", "deleted_at", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Immutable owner UUID metadata only (no FK to control-plane users).
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    messages: Mapped[list[TenantMessage]] = relationship(
        back_populates="conversation",
        order_by="TenantMessage.created_at",
        cascade="all, delete-orphan",
    )


class TenantMessage(TenantBase):
    """User prompt or assistant reply stored strictly inside the employee's tenant DB."""

    __tablename__ = "tenant_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="tenant_msg_role_valid"),
        CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="tenant_msg_latency_non_neg"),
        Index("ix_tenant_messages_conv_created", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tenant_conversations.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_usage: Mapped[dict[str, Any] | None] = mapped_column(JSONVariant, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )

    conversation: Mapped[TenantConversation] = relationship(back_populates="messages")
    citations: Mapped[list[TenantMessageCitation]] = relationship(
        back_populates="message",
        order_by="TenantMessageCitation.citation_rank",
        cascade="all, delete-orphan",
    )
    feedback_items: Mapped[list[TenantFeedback]] = relationship(
        back_populates="message",
        cascade="all, delete-orphan",
    )


class TenantMessageCitation(TenantBase):
    """Immutable citation snapshot stored in the tenant DB without cross-DB FKs to central documents."""

    __tablename__ = "tenant_message_citations"
    __table_args__ = (
        CheckConstraint("citation_rank >= 0", name="tenant_msg_cit_rank_non_neg"),
        CheckConstraint("page_number IS NULL OR page_number >= 1", name="tenant_msg_cit_page_pos"),
        Index("ix_tenant_msg_citations_msg_rank", "message_id", "citation_rank"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    message_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tenant_messages.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # Immutable reference UUIDs to central control-plane document/chunk; NO cross-DB FKs.
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), index=True, nullable=False)
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), index=True, nullable=True)
    source_chunk_id: Mapped[str] = mapped_column(String(64), nullable=False)
    document_title_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supporting_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    relevance_score: Mapped[float] = mapped_column(Float, nullable=False)
    citation_rank: Mapped[int] = mapped_column(Integer, nullable=False)

    message: Mapped[TenantMessage] = relationship(back_populates="citations")


class TenantFeedback(TenantBase):
    """Employee feedback stored strictly inside the employee's tenant DB (zero cross-DB FKs)."""

    __tablename__ = "tenant_feedback"
    __table_args__ = (
        CheckConstraint("rating IN ('helpful', 'unhelpful')", name="tenant_fb_rating_valid"),
        UniqueConstraint("message_id", "employee_id", name="uq_tenant_feedback_message_employee"),
        Index("ix_tenant_feedback_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    message_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tenant_messages.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), index=True, nullable=False)
    rating: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now()
    )

    message: Mapped[TenantMessage] = relationship(back_populates="feedback_items")

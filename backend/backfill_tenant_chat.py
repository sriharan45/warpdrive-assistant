"""Idempotent CLI & service to backfill legacy central chat history into employee tenant DBs (Phase 34)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass, field
import json
import logging
import uuid

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from backend.config import load_backend_settings
from backend.database import create_db_engine, create_session_factory, session_scope
from backend.models import (
    Conversation,
    EmployeeTenantDatabase,
    Feedback,
    Message,
    UsageEvent,
    User,
)
from backend.tenant_models import (
    TenantConversation,
    TenantFeedback,
    TenantMessage,
    TenantMessageCitation,
)
from backend.tenant_router import TenantClientManager

logger = logging.getLogger("tinylm.backend")


@dataclass
class BackfillStats:
    """Aggregate, redacted backfill execution summary (never contains chat text or URIs)."""

    dry_run: bool
    employees_scanned: int = 0
    employees_migrated: int = 0
    employees_skipped_unprovisioned: int = 0
    conversations_inserted: int = 0
    conversations_already_present: int = 0
    messages_inserted: int = 0
    messages_already_present: int = 0
    citations_inserted: int = 0
    citations_already_present: int = 0
    feedback_inserted: int = 0
    feedback_already_present: int = 0
    usage_ratings_synced: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "dry_run": self.dry_run,
            "employees_scanned": self.employees_scanned,
            "employees_migrated": self.employees_migrated,
            "employees_skipped_unprovisioned": self.employees_skipped_unprovisioned,
            "conversations_inserted": self.conversations_inserted,
            "conversations_already_present": self.conversations_already_present,
            "messages_inserted": self.messages_inserted,
            "messages_already_present": self.messages_already_present,
            "citations_inserted": self.citations_inserted,
            "citations_already_present": self.citations_already_present,
            "feedback_inserted": self.feedback_inserted,
            "feedback_already_present": self.feedback_already_present,
            "usage_ratings_synced": self.usage_ratings_synced,
            "errors": list(self.errors),
        }


def backfill_historical_chat_to_tenants(
    control_session: Session,
    *,
    tenant_manager: TenantClientManager | None = None,
    dry_run: bool = True,
    employee_id: uuid.UUID | None = None,
    emails: Sequence[str] | None = None,
) -> BackfillStats:
    """Migrate legacy central conversations/messages/citations/feedback into each owner's tenant DB.

    - Strictly routes each employee's rows only to that employee's registered tenant DB.
    - Preserves original UUIDs, timestamps (`created_at`, `updated_at`, `deleted_at`), titles,
      content, citation snapshots, and feedback records.
    - Defaults to `dry_run=True` (computes counts without opening writes or mutating rows).
    - Idempotent on repeated or retried runs using primary-key existence checks.
    """
    stats = BackfillStats(dry_run=bool(dry_run))
    if not dry_run and tenant_manager is None:
        raise ValueError("tenant_manager is required when dry_run=False.")

    normalized_emails = [e.strip().lower() for e in (emails or ()) if e and e.strip()]

    emp_stmt = select(User.id).where(
        User.id.in_(select(Conversation.employee_id).distinct())
    )
    if employee_id is not None:
        emp_stmt = emp_stmt.where(User.id == employee_id)
    if normalized_emails:
        emp_stmt = emp_stmt.where(User.email.in_(normalized_emails))
    emp_stmt = emp_stmt.order_by(User.id.asc())

    owner_ids = list(control_session.scalars(emp_stmt).all())
    for owner_id in owner_ids:
        stats.employees_scanned += 1
        tenant_row = control_session.scalar(
            select(EmployeeTenantDatabase).where(EmployeeTenantDatabase.employee_id == owner_id)
        )
        if (
            tenant_row is None
            or tenant_row.provisioning_status != "ready"
            or not tenant_row.encrypted_connection_uri
        ):
            stats.employees_skipped_unprovisioned += 1
            continue

        central_convs = list(
            control_session.scalars(
                select(Conversation)
                .where(Conversation.employee_id == owner_id)
                .options(
                    selectinload(Conversation.messages).selectinload(Message.citations),
                    selectinload(Conversation.messages).selectinload(Message.feedback_items),
                )
                .order_by(Conversation.created_at.asc(), Conversation.id.asc())
            ).all()
        )
        if not central_convs:
            continue

        if dry_run:
            # Estimate inserts accurately against tenant DB if manager is supplied; otherwise report central counts.
            if tenant_manager is not None:
                try:
                    with tenant_manager.lease_for_employee(
                        control_session, employee_id=owner_id, allow_suspended=True
                    ) as tenant:
                        with tenant.session_factory() as ts:
                            _tally_employee_rows(ts, owner_id=owner_id, central_convs=central_convs, stats=stats)
                            stats.employees_migrated += 1
                except Exception as exc:
                    stats.errors.append(f"employee:{owner_id}:{type(exc).__name__}")
            else:
                for conv in central_convs:
                    stats.conversations_inserted += 1
                    for msg in conv.messages:
                        stats.messages_inserted += 1
                        stats.citations_inserted += len(msg.citations)
                        for fb in msg.feedback_items:
                            if fb.employee_id == owner_id:
                                stats.feedback_inserted += 1
                stats.employees_migrated += 1
            continue

        assert tenant_manager is not None
        try:
            with tenant_manager.lease_for_employee(
                control_session, employee_id=owner_id, allow_suspended=True
            ) as tenant:
                with tenant.session_factory() as tenant_session:
                    rating_updates = _copy_employee_rows(
                        tenant_session,
                        owner_id=owner_id,
                        central_convs=central_convs,
                        stats=stats,
                    )
                    tenant_session.commit()
            for msg_id, rating in rating_updates:
                res = control_session.execute(
                    update(UsageEvent)
                    .where(
                        UsageEvent.employee_id == owner_id,
                        UsageEvent.message_id == msg_id,
                        UsageEvent.feedback_rating.is_(None),
                    )
                    .values(feedback_rating=rating)
                )
                stats.usage_ratings_synced += int(res.rowcount or 0)
            control_session.commit()
            stats.employees_migrated += 1
        except Exception as exc:
            control_session.rollback()
            logger.warning("Backfill failed for employee %s: %s", owner_id, type(exc).__name__)
            stats.errors.append(f"employee:{owner_id}:{type(exc).__name__}")

    return stats


def _tally_employee_rows(
    tenant_session: Session,
    *,
    owner_id: uuid.UUID,
    central_convs: list[Conversation],
    stats: BackfillStats,
) -> None:
    """Inspect existing rows inside tenant DB in read-only dry-run mode."""
    for conv in central_convs:
        if conv.employee_id != owner_id:
            raise ValueError("Cross-employee conversation ownership mismatch.")
        existing_conv = tenant_session.get(TenantConversation, conv.id)
        if existing_conv is None:
            stats.conversations_inserted += 1
        else:
            if existing_conv.employee_id != owner_id:
                raise ValueError("Existing tenant conversation belongs to different employee UUID.")
            stats.conversations_already_present += 1

        for msg in conv.messages:
            if tenant_session.get(TenantMessage, msg.id) is None:
                stats.messages_inserted += 1
            else:
                stats.messages_already_present += 1
            for cit in msg.citations:
                if tenant_session.get(TenantMessageCitation, cit.id) is None:
                    stats.citations_inserted += 1
                else:
                    stats.citations_already_present += 1
            for fb in msg.feedback_items:
                if fb.employee_id != owner_id:
                    continue
                if tenant_session.get(TenantFeedback, fb.id) is None:
                    stats.feedback_inserted += 1
                else:
                    stats.feedback_already_present += 1


def _copy_employee_rows(
    tenant_session: Session,
    *,
    owner_id: uuid.UUID,
    central_convs: list[Conversation],
    stats: BackfillStats,
) -> list[tuple[uuid.UUID, str]]:
    """Idempotently write owned central chat history into an employee's isolated tenant DB."""
    rating_updates: list[tuple[uuid.UUID, str]] = []
    for conv in central_convs:
        if conv.employee_id != owner_id:
            raise ValueError("Refusing to write conversation owned by a different employee.")

        existing_conv = tenant_session.get(TenantConversation, conv.id)
        if existing_conv is None:
            tenant_session.add(
                TenantConversation(
                    id=conv.id,
                    employee_id=conv.employee_id,
                    title=conv.title[:255],
                    created_at=conv.created_at,
                    updated_at=conv.updated_at,
                    deleted_at=conv.deleted_at,
                )
            )
            tenant_session.flush()
            stats.conversations_inserted += 1
        else:
            if existing_conv.employee_id != owner_id:
                raise ValueError("Tenant DB conversation ownership mismatch.")
            stats.conversations_already_present += 1

        for msg in conv.messages:
            existing_msg = tenant_session.get(TenantMessage, msg.id)
            if existing_msg is None:
                tenant_session.add(
                    TenantMessage(
                        id=msg.id,
                        conversation_id=msg.conversation_id,
                        role=msg.role,
                        content=msg.content,
                        provider=msg.provider,
                        model_name=msg.model_name,
                        latency_ms=msg.latency_ms,
                        token_usage=msg.token_usage,
                        created_at=msg.created_at,
                    )
                )
                tenant_session.flush()
                stats.messages_inserted += 1
            else:
                stats.messages_already_present += 1

            for cit in msg.citations:
                if tenant_session.get(TenantMessageCitation, cit.id) is None:
                    tenant_session.add(
                        TenantMessageCitation(
                            id=cit.id,
                            message_id=cit.message_id,
                            document_id=cit.document_id,
                            chunk_id=cit.chunk_id,
                            source_chunk_id=cit.source_chunk_id,
                            document_title_snapshot=cit.document_title_snapshot[:255],
                            original_filename_snapshot=cit.original_filename_snapshot[:255],
                            page_number=cit.page_number,
                            supporting_excerpt=cit.supporting_excerpt,
                            relevance_score=float(cit.relevance_score),
                            citation_rank=int(cit.citation_rank),
                        )
                    )
                    stats.citations_inserted += 1
                else:
                    stats.citations_already_present += 1

            for fb in msg.feedback_items:
                if fb.employee_id != owner_id:
                    continue
                existing_fb = tenant_session.get(TenantFeedback, fb.id)
                if existing_fb is None:
                    by_pair = tenant_session.scalar(
                        select(TenantFeedback).where(
                            TenantFeedback.message_id == fb.message_id,
                            TenantFeedback.employee_id == owner_id,
                        )
                    )
                    if by_pair is None:
                        tenant_session.add(
                            TenantFeedback(
                                id=fb.id,
                                message_id=fb.message_id,
                                employee_id=fb.employee_id,
                                rating=fb.rating,
                                reason=fb.reason,
                                created_at=fb.created_at,
                                updated_at=fb.updated_at,
                            )
                        )
                        stats.feedback_inserted += 1
                    else:
                        stats.feedback_already_present += 1
                else:
                    stats.feedback_already_present += 1
                rating_updates.append((msg.id, fb.rating))

    return rating_updates


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Idempotently backfill legacy central conversations/messages/citations/feedback "
            "into each employee's dedicated Neon tenant database. Defaults to --dry-run."
        )
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Execute writes into employee tenant databases. Omit for safe read-only dry-run.",
    )
    parser.add_argument(
        "--email",
        action="append",
        dest="emails",
        default=None,
        help="Restrict backfill to specific employee email(s) (repeatable).",
    )
    parser.add_argument(
        "--employee-id",
        default=None,
        help="Restrict backfill to a single employee UUID.",
    )
    args = parser.parse_args(argv)

    settings = load_backend_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL must be configured.")

    target_emp_id = uuid.UUID(args.employee_id) if args.employee_id else None
    dry_run = not bool(args.execute)

    if not dry_run and not settings.tenant_secret_encryption_key:
        raise RuntimeError("TENANT_SECRET_ENCRYPTION_KEY must be configured for --execute.")

    engine = create_db_engine(settings.database_url)
    manager: TenantClientManager | None = (
        TenantClientManager(settings=settings, tenant_memory_factory=lambda _u, _e, _s: None)
        if settings.tenant_secret_encryption_key
        else None
    )
    try:
        factory = create_session_factory(engine)
        with session_scope(factory) as session:
            summary = backfill_historical_chat_to_tenants(
                session,
                tenant_manager=manager,
                dry_run=dry_run,
                employee_id=target_emp_id,
                emails=args.emails,
            )
        print(json.dumps(summary.to_dict()))
        return 1 if summary.errors else 0
    finally:
        if manager is not None:
            manager.close_all()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())

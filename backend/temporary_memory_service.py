"""Employee-specific temporary memory service with PostgreSQL RLS & retention rules (Phase 34)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import html
import logging
import re
from typing import Any, Mapping, Sequence
import uuid

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from backend.memory_service import contains_sensitive_secret
from backend.models import EmployeeTemporaryMemory, utcnow

logger = logging.getLogger(__name__)

VALID_TEMPORARY_MEMORY_TYPES = frozenset({"task", "plan", "work_progress", "event"})
VALID_TEMPORARY_MEMORY_STATUSES = frozenset({"active", "completed", "cancelled"})

_TOKEN_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "this",
        "that",
        "from",
        "have",
        "has",
        "need",
        "plan",
        "planning",
        "will",
        "are",
        "was",
        "were",
        "been",
        "about",
        "today",
        "tomorrow",
        "pending",
        "task",
        "tasks",
        "work",
        "my",
        "our",
        "your",
    }
)


@dataclass(frozen=True)
class TemporaryMemoryItem:
    """Normalized temporary employee memory record."""

    id: str
    employee_id: str
    memory_content: str
    memory_type: str
    source_conversation_id: str | None
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    event_at: datetime | None
    status: str
    metadata: dict[str, Any]


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _require_uuid(raw_id: str | uuid.UUID, field_name: str = "employee_id") -> uuid.UUID:
    if isinstance(raw_id, uuid.UUID):
        return raw_id
    cleaned = str(raw_id or "").strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty UUID.")
    return uuid.UUID(cleaned)


def _is_postgres_session(session: Session) -> bool:
    bind = session.get_bind()
    return bind is not None and getattr(bind.dialect, "name", "") == "postgresql"


_GENERAL_TEMP_RECALL_RE = re.compile(
    r"\b(?:"
    r"(?:pending|open|my|upcoming|current|today(?:'s)?)\s+(?:tasks?|plans?|events?|deadlines?|todos?|to-dos?|work|projects?)|"
    r"to-?do\s+list|timesheet|work\s+progress|worked\s+on|schedule|"
    r"what\s+did\s+i\s+(?:say|mention|note|complete|finish|work\s+on|plan)|"
    r"remind\s+me\s+(?:of|about)?\s*(?:my\s+)?(?:tasks?|plans?|work|progress|notes?|schedule)|"
    r"prior\s+notes?|anything\s+(?:pending|planned|upcoming)"
    r")\b",
    re.IGNORECASE,
)


def apply_employee_rls_context(session: Session, employee_id: uuid.UUID) -> None:
    """Bind transaction-local PostgreSQL RLS employee identity and clear cleanup flag."""
    if _is_postgres_session(session):
        session.execute(
            text(
                "SELECT set_config('app.current_employee_id', :eid, true), "
                "set_config('app.cleanup_expired_only', '', true)"
            ),
            {"eid": str(employee_id)},
        )


def _stem_token(tok: str) -> str:
    if len(tok) >= 5 and tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        return tok[:-1]
    return tok


def _content_tokens(text_val: str) -> set[str]:
    return {
        _stem_token(tok)
        for tok in re.findall(r"[a-z0-9]{2,}", (text_val or "").lower())
        if tok not in _TOKEN_STOPWORDS and (len(tok) >= 3 or tok.isdigit())
    }


def _item_search_tokens(item: TemporaryMemoryItem) -> set[str]:
    extra_parts = [item.memory_content, item.memory_type.replace("_", " ")]
    if item.event_at is not None:
        extra_parts.append(item.event_at.strftime("%B %d %A %Y-%m-%d"))
    return _content_tokens(" ".join(extra_parts))


def _to_item(row: EmployeeTemporaryMemory) -> TemporaryMemoryItem:
    return TemporaryMemoryItem(
        id=str(row.id),
        employee_id=str(row.employee_id),
        memory_content=row.memory_content,
        memory_type=row.memory_type,
        source_conversation_id=str(row.source_conversation_id) if row.source_conversation_id else None,
        created_at=_as_utc(row.created_at) or utcnow(),
        updated_at=_as_utc(row.updated_at) or utcnow(),
        expires_at=_as_utc(row.expires_at) or utcnow(),
        event_at=_as_utc(row.event_at),
        status=row.status,
        metadata=dict(row.extra_metadata or {}),
    )


def compute_temporary_expires_at(
    *,
    now: datetime,
    default_days: int = 7,
    duration_days: int | None = None,
    event_at: datetime | None = None,
) -> datetime:
    """Compute retention deadline honoring explicit durations AND keeping future events until day end."""
    now_utc = _as_utc(now) or utcnow()
    if duration_days is not None:
        bounded = max(1, min(int(duration_days), 365))
        base_expiry = now_utc + timedelta(days=bounded)
    else:
        base_expiry = now_utc + timedelta(days=max(1, int(default_days)))

    if event_at is not None:
        ev_utc = _as_utc(event_at)
        assert ev_utc is not None
        # Future-dated tasks/events remain available until end of event day even if duration_days/default is shorter.
        event_end = ev_utc.replace(hour=23, minute=59, second=59, microsecond=0)
        return max(base_expiry, event_end)
    return base_expiry


def format_temporary_memories_for_prompt(items: Sequence[TemporaryMemoryItem]) -> str:
    """Render non-expired temporary employee memories in an XML-safe prompt block."""
    lines: list[str] = []
    for idx, item in enumerate(items, start=1):
        safe_content = html.escape(" ".join((item.memory_content or "").split()), quote=False)
        if not safe_content:
            continue
        meta_parts = [
            f"type={html.escape(item.memory_type, quote=False)}",
            f"status={html.escape(item.status, quote=False)}",
            f"recorded={item.created_at.date().isoformat()}",
        ]
        if item.event_at is not None:
            meta_parts.append(f"event_date={item.event_at.date().isoformat()}")
        meta_parts.append(f"expires={item.expires_at.date().isoformat()}")
        lines.append(f"[T{idx}] ({', '.join(meta_parts)}) {safe_content}")
    return "\n".join(lines)


class TemporaryMemoryService:
    """CRUD, lifecycle retention, and RAG search over employee_temporary_memories."""

    def __init__(
        self,
        *,
        default_retention_days: int = 7,
        default_top_k: int = 5,
        cleanup_on_read: bool = True,
    ) -> None:
        self.default_retention_days = max(1, int(default_retention_days))
        self.default_top_k = max(1, int(default_top_k))
        self.cleanup_on_read = bool(cleanup_on_read)

    def create_memory(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID,
        memory_content: str,
        memory_type: str = "task",
        source_conversation_id: str | uuid.UUID | None = None,
        event_at: datetime | None = None,
        duration_days: int | None = None,
        status: str = "active",
        metadata: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> TemporaryMemoryItem:
        emp_uuid = _require_uuid(employee_id, "employee_id")
        cleaned = " ".join((memory_content or "").split()).strip()
        if not cleaned:
            raise ValueError("Temporary memory content cannot be empty.")
        if contains_sensitive_secret(cleaned):
            raise ValueError("Sensitive credentials or secrets cannot be stored in temporary memory.")
        if memory_type not in VALID_TEMPORARY_MEMORY_TYPES:
            raise ValueError(f"Unsupported temporary memory_type: {memory_type!r}.")
        if status not in VALID_TEMPORARY_MEMORY_STATUSES:
            raise ValueError(f"Unsupported temporary memory status: {status!r}.")

        conv_uuid = _require_uuid(source_conversation_id, "source_conversation_id") if source_conversation_id else None
        now_utc = _as_utc(now) or utcnow()
        expires_at = compute_temporary_expires_at(
            now=now_utc,
            default_days=self.default_retention_days,
            duration_days=duration_days,
            event_at=event_at,
        )

        apply_employee_rls_context(session, emp_uuid)

        row = EmployeeTemporaryMemory(
            employee_id=emp_uuid,
            memory_content=cleaned,
            memory_type=memory_type,
            source_conversation_id=conv_uuid,
            created_at=now_utc,
            updated_at=now_utc,
            expires_at=expires_at,
            event_at=_as_utc(event_at),
            status=status,
            extra_metadata=dict(metadata or {}),
        )
        session.add(row)
        session.flush()
        return _to_item(row)

    def list_memories(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID,
        include_expired: bool = False,
        include_inactive: bool = False,
        limit: int = 50,
        now: datetime | None = None,
    ) -> list[TemporaryMemoryItem]:
        emp_uuid = _require_uuid(employee_id, "employee_id")
        now_utc = _as_utc(now) or utcnow()
        bounded = max(1, min(int(limit), 100))

        if self.cleanup_on_read and not include_expired:
            self.cleanup_expired_memories(session, employee_id=emp_uuid, now=now_utc)

        apply_employee_rls_context(session, emp_uuid)
        stmt = select(EmployeeTemporaryMemory).where(EmployeeTemporaryMemory.employee_id == emp_uuid)
        if not include_inactive:
            stmt = stmt.where(EmployeeTemporaryMemory.status == "active")
        if not include_expired:
            stmt = stmt.where(EmployeeTemporaryMemory.expires_at > now_utc)
        stmt = stmt.order_by(EmployeeTemporaryMemory.updated_at.desc(), EmployeeTemporaryMemory.created_at.desc()).limit(
            bounded
        )
        rows = session.scalars(stmt).all()
        items = [_to_item(row) for row in rows]
        if not include_expired:
            items = [item for item in items if item.expires_at > now_utc]
        return items

    def search_relevant_memories(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID,
        query: str,
        limit: int | None = None,
        now: datetime | None = None,
    ) -> list[TemporaryMemoryItem]:
        """Return active, non-expired temporary memories ranked for relevance + recency."""
        emp_uuid = _require_uuid(employee_id, "employee_id")
        top_k = max(1, int(limit if limit is not None else self.default_top_k))
        now_utc = _as_utc(now) or utcnow()

        candidates = self.list_memories(
            session,
            employee_id=emp_uuid,
            include_expired=False,
            include_inactive=False,
            limit=max(top_k * 4, 20),
            now=now_utc,
        )
        if not candidates:
            return []

        q_tokens = _content_tokens(query)
        is_general_recall = bool(_GENERAL_TEMP_RECALL_RE.search(query or ""))
        q_lower = (query or "").lower()

        scored_with_overlap: list[tuple[int, int, float, TemporaryMemoryItem]] = []
        for idx, item in enumerate(candidates):
            overlap = len(q_tokens & _item_search_tokens(item)) if q_tokens else 0
            recency_rank = -idx
            scored_with_overlap.append((overlap, 0, float(recency_rank), item))

        max_overlap = max((row[0] for row in scored_with_overlap), default=0)
        scored: list[tuple[int, int, float, TemporaryMemoryItem]] = []
        for overlap, _, recency_rank, item in scored_with_overlap:
            # If any memories explicitly match query keywords, exclude zero-overlap memories.
            if max_overlap > 0:
                if overlap == 0:
                    continue
                scored.append((overlap, 0, recency_rank, item))
                continue

            # Otherwise require explicit recall/timesheet/task-list intent to include recent items.
            if not is_general_recall:
                continue

            type_boost = 0
            if ("timesheet" in q_lower or "progress" in q_lower or "worked on" in q_lower) and item.memory_type in {
                "work_progress",
                "task",
            }:
                type_boost = 1
            elif ("plan" in q_lower or "schedule" in q_lower or "event" in q_lower) and item.memory_type in {
                "plan",
                "event",
            }:
                type_boost = 1
            scored.append((overlap, type_boost, recency_rank, item))

        scored.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
        return [item for _, _, _, item in scored[:top_k]]

    def get_memory(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID,
        memory_id: str | uuid.UUID,
    ) -> TemporaryMemoryItem | None:
        emp_uuid = _require_uuid(employee_id, "employee_id")
        mem_uuid = _require_uuid(memory_id, "memory_id")
        apply_employee_rls_context(session, emp_uuid)
        row = session.scalar(
            select(EmployeeTemporaryMemory).where(
                EmployeeTemporaryMemory.id == mem_uuid,
                EmployeeTemporaryMemory.employee_id == emp_uuid,
            )
        )
        return _to_item(row) if row is not None else None

    def update_memory(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID,
        memory_id: str | uuid.UUID,
        memory_content: str | None = None,
        status: str | None = None,
        duration_days: int | None = None,
        event_at: datetime | None = None,
        clear_event_at: bool = False,
        now: datetime | None = None,
    ) -> TemporaryMemoryItem | None:
        emp_uuid = _require_uuid(employee_id, "employee_id")
        mem_uuid = _require_uuid(memory_id, "memory_id")
        apply_employee_rls_context(session, emp_uuid)

        row = session.scalar(
            select(EmployeeTemporaryMemory).where(
                EmployeeTemporaryMemory.id == mem_uuid,
                EmployeeTemporaryMemory.employee_id == emp_uuid,
            )
        )
        if row is None:
            return None

        now_utc = _as_utc(now) or utcnow()
        if memory_content is not None:
            cleaned = " ".join(memory_content.split()).strip()
            if not cleaned:
                raise ValueError("Temporary memory content cannot be empty.")
            if contains_sensitive_secret(cleaned):
                raise ValueError("Sensitive credentials or secrets cannot be stored in temporary memory.")
            row.memory_content = cleaned
        if status is not None:
            if status not in VALID_TEMPORARY_MEMORY_STATUSES:
                raise ValueError(f"Unsupported temporary memory status: {status!r}.")
            row.status = status
        if clear_event_at:
            row.event_at = None
        elif event_at is not None:
            row.event_at = _as_utc(event_at)
        if duration_days is not None or (event_at is not None and not clear_event_at):
            row.expires_at = compute_temporary_expires_at(
                now=now_utc,
                default_days=self.default_retention_days,
                duration_days=duration_days,
                event_at=row.event_at,
            )
        row.updated_at = now_utc
        session.flush()
        return _to_item(row)

    def delete_memory(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID,
        memory_id: str | uuid.UUID,
    ) -> bool:
        emp_uuid = _require_uuid(employee_id, "employee_id")
        mem_uuid = _require_uuid(memory_id, "memory_id")
        apply_employee_rls_context(session, emp_uuid)
        result = session.execute(
            delete(EmployeeTemporaryMemory).where(
                EmployeeTemporaryMemory.id == mem_uuid,
                EmployeeTemporaryMemory.employee_id == emp_uuid,
            )
        )
        session.flush()
        return int(result.rowcount or 0) > 0

    def apply_task_status_update(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID,
        query_text: str,
        target_status: str,
        updated_content: str | None = None,
        now: datetime | None = None,
    ) -> list[TemporaryMemoryItem]:
        """Update matching active temporary memories when a task/plan is completed or cancelled."""
        if target_status not in {"completed", "cancelled"}:
            raise ValueError(f"Invalid target_status: {target_status!r}.")
        emp_uuid = _require_uuid(employee_id, "employee_id")
        now_utc = _as_utc(now) or utcnow()
        apply_employee_rls_context(session, emp_uuid)

        active_rows = session.scalars(
            select(EmployeeTemporaryMemory)
            .where(
                EmployeeTemporaryMemory.employee_id == emp_uuid,
                EmployeeTemporaryMemory.status == "active",
                EmployeeTemporaryMemory.expires_at > now_utc,
            )
            .order_by(EmployeeTemporaryMemory.updated_at.desc())
        ).all()
        q_tokens = _content_tokens(query_text)
        best_row: EmployeeTemporaryMemory | None = None
        best_overlap = 0
        for row in active_rows:
            overlap = len(q_tokens & _content_tokens(row.memory_content))
            if overlap > best_overlap:
                best_overlap = overlap
                best_row = row

        if best_row is None or best_overlap < 1:
            return []

        best_row.status = target_status
        best_row.updated_at = now_utc
        if updated_content and " ".join(updated_content.split()).strip():
            safe_updated = " ".join(updated_content.split()).strip()
            if not contains_sensitive_secret(safe_updated):
                best_row.memory_content = safe_updated
        session.flush()
        return [_to_item(best_row)]

    def cleanup_expired_memories(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID | None = None,
        now: datetime | None = None,
    ) -> int:
        """Delete expired temporary memory rows (strictly expired rows only in global cleanup mode)."""
        now_utc = _as_utc(now) or utcnow()
        stmt = delete(EmployeeTemporaryMemory).where(EmployeeTemporaryMemory.expires_at <= now_utc)
        use_global_rls_cleanup = False
        if employee_id is not None:
            emp_uuid = _require_uuid(employee_id, "employee_id")
            apply_employee_rls_context(session, emp_uuid)
            stmt = stmt.where(EmployeeTemporaryMemory.employee_id == emp_uuid)
        elif _is_postgres_session(session):
            rls_enforced = bool(
                session.execute(text("SELECT row_security_active('employee_temporary_memories'::regclass)")).scalar()
            )
            if rls_enforced:
                # PostgreSQL applies FOR SELECT RLS to DELETE ... WHERE statements; when RLS is enforced
                # for a non-bypass role, omit WHERE so emp_temp_mem_delete_expired deletes expired rows
                # using DB CURRENT_TIMESTAMP without granting cross-employee SELECT visibility.
                use_global_rls_cleanup = True
                stmt = delete(EmployeeTemporaryMemory)
                session.execute(
                    text(
                        "SELECT set_config('app.current_employee_id', '', true), "
                        "set_config('app.cleanup_expired_only', 'true', true)"
                    )
                )
        try:
            result = session.execute(stmt)
            session.flush()
            return int(result.rowcount or 0)
        finally:
            if use_global_rls_cleanup:
                session.execute(text("SELECT set_config('app.cleanup_expired_only', '', true)"))

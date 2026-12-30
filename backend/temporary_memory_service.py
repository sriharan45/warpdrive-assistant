"""Employee-specific tenant-local temporary memory service (Phase 34)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import html
import logging
import re
from typing import Any, Mapping, Sequence
import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.memory_service import IST_TIMEZONE, contains_sensitive_secret, resolve_current_date_iso
from backend.models import utcnow
from backend.tenant_models import TenantPrivateConversationNote, TenantTemporaryMemory

logger = logging.getLogger(__name__)

VALID_TEMPORARY_MEMORY_TYPES = frozenset({"task", "plan", "work_progress", "event"})
VALID_TEMPORARY_MEMORY_STATUSES = frozenset({"active", "completed", "cancelled"})

_MONTH_NAMES: dict[str, int] = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
_WEEKDAY_PREFIX_PATTERN = r"(?:(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday),?\s+)?"
_MONTH_PATTERN = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)


def extract_explicit_event_date(
    text: str,
    *,
    reference_date: date | None = None,
    roll_forward_if_past: bool = False,
) -> date | None:
    """Parse explicit YYYY-MM-DD, '28 December 2026', or 'December 28, 2026' dates deterministically."""
    cleaned = " ".join((text or "").split()).strip()
    if not cleaned:
        return None

    iso_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", cleaned)
    if iso_match:
        try:
            return date.fromisoformat(iso_match.group(1))
        except ValueError:
            return None

    day_first = re.search(
        rf"\b{_WEEKDAY_PREFIX_PATTERN}(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH_PATTERN}(?:,?\s+(\d{{4}}))?\b",
        cleaned,
        re.IGNORECASE,
    )
    month_first = re.search(
        rf"\b{_WEEKDAY_PREFIX_PATTERN}{_MONTH_PATTERN}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b",
        cleaned,
        re.IGNORECASE,
    )

    month: int | None = None
    day: int | None = None
    explicit_year: int | None = None
    if day_first is not None:
        day = int(day_first.group(1))
        month = _MONTH_NAMES[day_first.group(2).lower()]
        explicit_year = int(day_first.group(3)) if day_first.group(3) else None
    elif month_first is not None:
        month = _MONTH_NAMES[month_first.group(1).lower()]
        day = int(month_first.group(2))
        explicit_year = int(month_first.group(3)) if month_first.group(3) else None

    if month is None or day is None:
        return None

    if explicit_year is not None:
        try:
            return date(explicit_year, month, day)
        except ValueError:
            return None

    ref = reference_date or datetime.now(IST_TIMEZONE).date()
    try:
        candidate = date(ref.year, month, day)
    except ValueError:
        return None
    if roll_forward_if_past and candidate < ref:
        try:
            return date(ref.year + 1, month, day)
        except ValueError:
            return None
    return candidate


def resolve_temporary_memory_presentation(
    item: "TemporaryMemoryItem",
    *,
    reference_date_iso: str | None = None,
) -> tuple[str, date | None]:
    """Compute presentation state (active/completed/cancelled/overdue/past_event) without mutating item."""
    ref_iso = resolve_current_date_iso(reference_date_iso)
    try:
        ref_date = date.fromisoformat(ref_iso[:10])
    except ValueError:
        ref_date = datetime.now(IST_TIMEZONE).date()

    event_date: date | None = None
    if item.event_at is not None:
        dt = item.event_at if item.event_at.tzinfo is not None else item.event_at.replace(tzinfo=timezone.utc)
        event_date = dt.astimezone(IST_TIMEZONE).date()
    else:
        event_date = extract_explicit_event_date(item.memory_content, reference_date=ref_date)

    if item.status == "completed":
        return "completed", event_date
    if item.status == "cancelled":
        return "cancelled", event_date
    if event_date is not None and event_date < ref_date:
        if item.memory_type in {"plan", "event"}:
            return "past_event", event_date
        return "overdue", event_date
    return "active", event_date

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


_GENERAL_TEMP_RECALL_RE = re.compile(
    r"\b(?:"
    r"(?:pending|open|my|upcoming|current|today(?:'s)?)\s+(?:tasks?|plans?|events?|deadlines?|todos?|to-dos?|work|projects?)|"
    r"what\s+tasks?\s+do\s+i\s+(?:currently\s+)?(?:have|need)\s+(?:pending|open|left)?|"
    r"what\s+are\s+my\s+(?:(?:current|pending|open|upcoming)\s+)?(?:tasks?|to-?dos?|deadlines?)|"
    r"(?:list|show)\s+my\s+(?:pending\s+|current\s+|open\s+)?(?:tasks?|to-?dos?)|"
    r"what\s+(?:is|are)\s+left\s+for\s+me\s+to\s+do|"
    r"to-?do\s+list|timesheet|work\s+progress|worked\s+on|schedule|"
    r"what\s+did\s+i\s+(?:say|mention|note|complete|finish|work\s+on|plan)|"
    r"remind\s+me\s+(?:of|about)?\s*(?:my\s+)?(?:tasks?|plans?|work|progress|notes?|schedule)|"
    r"prior\s+notes?|anything\s+(?:pending|planned|upcoming)"
    r")\b",
    re.IGNORECASE,
)

_LEAVE_READINESS_RE = re.compile(
    r"\b(?:i\s+(?:am\s+)?(?:planning|plan|intend|want|hope|need|would\s+like)\b|"
    r"can\s+i\s+(?:get|take|request|apply\s+for)\b|my\s+(?:planned\s+)?leave\b)"
    r".{0,100}\b(?:leave|vacation|time\s+off|pto)\b|"
    r"\b(?:leave|vacation|time\s+off|pto)\b.{0,100}\b(?:my\s+tasks?|pending\s+work|workload|deadline)\b",
    re.IGNORECASE,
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


def _to_item(row: TenantTemporaryMemory) -> TemporaryMemoryItem:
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
    default_days: int = 30,
    duration_days: int | None = None,
    event_at: datetime | None = None,
) -> datetime:
    """Apply a strict 30-day maximum retention window; event dates never extend data retention."""
    now_utc = _as_utc(now) or utcnow()
    requested_days = duration_days if duration_days is not None else default_days
    bounded_days = max(1, min(int(requested_days), 30))
    return now_utc + timedelta(days=bounded_days)


def format_temporary_memories_for_prompt(
    items: Sequence[TemporaryMemoryItem],
    *,
    current_date_iso: str | None = None,
) -> str:
    """Render non-expired temporary employee memories in an XML-safe prompt block with temporal state."""
    ref_iso = resolve_current_date_iso(current_date_iso)
    lines: list[str] = []
    for idx, item in enumerate(items, start=1):
        safe_content = html.escape(" ".join((item.memory_content or "").split()), quote=False)
        if not safe_content:
            continue
        presentation_state, event_date = resolve_temporary_memory_presentation(item, reference_date_iso=ref_iso)
        meta_parts = [
            f"type={html.escape(item.memory_type, quote=False)}",
            f"status={html.escape(item.status, quote=False)}",
            f"presentation_state={presentation_state}",
            f"reference_date_ist={ref_iso}",
            f"recorded={item.created_at.date().isoformat()}",
        ]
        if event_date is not None:
            meta_parts.append(f"event_date={event_date.isoformat()}")
        meta_parts.append(f"expires={item.expires_at.date().isoformat()}")
        lines.append(f"[T{idx}] ({', '.join(meta_parts)}) {safe_content}")
    return "\n".join(lines)


class TemporaryMemoryService:
    """CRUD, lifecycle retention, and search over tenant_temporary_memories in a tenant DB."""

    def __init__(
        self,
        *,
        default_retention_days: int = 30,
        default_top_k: int = 5,
        cleanup_on_read: bool = True,
    ) -> None:
        self.default_retention_days = max(1, min(int(default_retention_days), 30))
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

        row = TenantTemporaryMemory(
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

        # Preserve expired rows when the caller explicitly asks to inspect them.
        if self.cleanup_on_read and not include_expired:
            self.cleanup_expired_memories(session, employee_id=emp_uuid, now=now_utc)

        stmt = select(TenantTemporaryMemory).where(TenantTemporaryMemory.employee_id == emp_uuid)
        if not include_inactive:
            stmt = stmt.where(TenantTemporaryMemory.status == "active")
        if not include_expired:
            stmt = stmt.where(TenantTemporaryMemory.expires_at > now_utc)
        stmt = stmt.order_by(TenantTemporaryMemory.updated_at.desc(), TenantTemporaryMemory.created_at.desc()).limit(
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
        is_task_recall = bool(re.search(
            r"\bwhat\s+tasks?\s+do\s+i\b|\b(?:pending|current|open|upcoming)\s+(?:tasks?|work)\b|"
            r"\b(?:list|show)\s+my\s+(?:pending\s+|current\s+|open\s+)?(?:tasks?|work)\b|"
            r"\bwhat\s+(?:is|are)\s+left\s+for\s+me\s+to\s+do\b",
            query or "",
            re.IGNORECASE,
        ))
        is_plan_recall = bool(re.search(r"\b(?:plans?|schedule|events?)\b", query or "", re.IGNORECASE))
        is_leave_readiness = bool(_LEAVE_READINESS_RE.search(query or ""))
        q_lower = (query or "").lower()
        max_overlap = max(
            (len(q_tokens & _item_search_tokens(item)) for item in candidates),
            default=0,
        )

        # Leave-readiness questions need task/work context even when the original task message
        # contains no words in common with "leave" (e.g. "finish two tasks in 8 days").
        scored: list[tuple[int, int, int, float, TemporaryMemoryItem]] = []
        for idx, item in enumerate(candidates):
            overlap = len(q_tokens & _item_search_tokens(item)) if q_tokens else 0
            recency_rank = -idx
            if is_task_recall and item.memory_type in {"task", "work_progress"}:
                # A direct "what tasks are pending?" request must return the employee's
                # active tasks even when none of the task words overlap the query.
                scored.append((3, overlap, 0, float(recency_rank), item))
                continue
            if (is_plan_recall and is_general_recall) and item.memory_type in {"plan", "event"}:
                scored.append((3, overlap, 1, float(recency_rank), item))
                continue
            if is_leave_readiness and item.memory_type in {"task", "work_progress"}:
                scored.append((1, overlap, 0, float(recency_rank), item))
                continue
            if overlap > 0:
                scored.append((2 if is_leave_readiness else 0, overlap, 0, float(recency_rank), item))
                continue
            # Preserve strict relevance when the query already matches a memory: generic recall
            # must not pull in unrelated plans merely because some other item matched.
            if max_overlap > 0 and overlap == 0:
                continue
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
            scored.append((0, 0, type_boost, float(recency_rank), item))

        scored.sort(key=lambda row: (row[0], row[1], row[2], row[3]), reverse=True)
        return [item for _, _, _, _, item in scored[:top_k]]

    def get_memory(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID,
        memory_id: str | uuid.UUID,
        now: datetime | None = None,
    ) -> TemporaryMemoryItem | None:
        emp_uuid = _require_uuid(employee_id, "employee_id")
        mem_uuid = _require_uuid(memory_id, "memory_id")
        now_utc = _as_utc(now) or utcnow()
        row = session.scalar(
            select(TenantTemporaryMemory).where(
                TenantTemporaryMemory.id == mem_uuid,
                TenantTemporaryMemory.employee_id == emp_uuid,
                TenantTemporaryMemory.expires_at > now_utc,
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

        row = session.scalar(
            select(TenantTemporaryMemory).where(
                TenantTemporaryMemory.id == mem_uuid,
                TenantTemporaryMemory.employee_id == emp_uuid,
            )
        )
        if row is None:
            return None

        now_utc = _as_utc(now) or utcnow()
        if (_as_utc(row.expires_at) or now_utc) <= now_utc:
            # Expired records must never be revived by an edit that extends retention.
            session.delete(row)
            session.flush()
            return None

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
        result = session.execute(
            delete(TenantTemporaryMemory).where(
                TenantTemporaryMemory.id == mem_uuid,
                TenantTemporaryMemory.employee_id == emp_uuid,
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

        active_rows = session.scalars(
            select(TenantTemporaryMemory)
            .where(
                TenantTemporaryMemory.employee_id == emp_uuid,
                TenantTemporaryMemory.status == "active",
                TenantTemporaryMemory.expires_at > now_utc,
            )
            .order_by(TenantTemporaryMemory.updated_at.desc())
        ).all()
        q_tokens = _content_tokens(query_text)
        best_row: TenantTemporaryMemory | None = None
        best_overlap = 0
        tied_best_rows: list[TenantTemporaryMemory] = []
        for row in active_rows:
            overlap = len(q_tokens & _content_tokens(row.memory_content))
            if overlap > best_overlap:
                best_overlap = overlap
                best_row = row
                tied_best_rows = [row]
            elif overlap > 0 and overlap == best_overlap:
                tied_best_rows.append(row)

        # Never guess between multiple tasks with the same keyword-match score.
        # A later update timestamp is not evidence that the user meant that task.
        if best_row is None or best_overlap < 1 or len(tied_best_rows) != 1:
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
        """Physically delete expired temporary memories and 30-day-old private recall notes."""
        now_utc = _as_utc(now) or utcnow()
        stmt = delete(TenantTemporaryMemory).where(TenantTemporaryMemory.expires_at <= now_utc)
        notes_stmt = delete(TenantPrivateConversationNote).where(
            TenantPrivateConversationNote.created_at <= now_utc - timedelta(days=30)
        )
        if employee_id is not None:
            emp_uuid = _require_uuid(employee_id, "employee_id")
            stmt = stmt.where(TenantTemporaryMemory.employee_id == emp_uuid)
            notes_stmt = notes_stmt.where(TenantPrivateConversationNote.employee_id == emp_uuid)
        deleted_memories = session.execute(stmt)
        deleted_notes = session.execute(notes_stmt)
        session.flush()
        return int(deleted_memories.rowcount or 0) + int(deleted_notes.rowcount or 0)

    def record_private_conversation_note(
        self,
        session: Session,
        *,
        employee_id: str | uuid.UUID,
        note_content: str,
        conversation_id: str | uuid.UUID | None = None,
        recorded_date: str | None = None,
        now: datetime | None = None,
    ) -> None:
        """Persist private personal-recall conversation context strictly inside the tenant's DB."""
        emp_uuid = _require_uuid(employee_id, "employee_id")
        cleaned = " ".join((note_content or "").split()).strip()
        if not cleaned or contains_sensitive_secret(cleaned):
            return
        conv_uuid = _require_uuid(conversation_id, "conversation_id") if conversation_id else None
        now_utc = _as_utc(now) or utcnow()
        session.add(
            TenantPrivateConversationNote(
                employee_id=emp_uuid,
                conversation_id=conv_uuid,
                note_content=cleaned[:2000],
                recorded_date=recorded_date or now_utc.date().isoformat(),
                created_at=now_utc,
            )
        )
        session.flush()

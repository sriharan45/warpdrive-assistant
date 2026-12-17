"""Application-level daily call budget for optional employee-memory Gemini operations."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models import UsageEvent


def _utc_day_window(now: datetime | None = None) -> tuple[datetime, datetime]:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    else:
        current = current.astimezone(timezone.utc)
    start = datetime.combine(current.date(), time.min, tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def memory_api_budget_available(
    session: Session,
    *,
    employee_id: str | uuid.UUID,
    per_employee_limit: int,
    global_daily_limit: int,
    now: datetime | None = None,
) -> bool:
    """Return whether this employee and the whole installation have memory-call budget left today."""
    employee_uuid = employee_id if isinstance(employee_id, uuid.UUID) else uuid.UUID(str(employee_id))
    start, end = _utc_day_window(now)
    filters = (
        UsageEvent.provider == "gemini",
        UsageEvent.model_name.like("memory:%"),
        UsageEvent.created_at >= start,
        UsageEvent.created_at < end,
    )
    emp_count = int(
        session.scalar(
            select(func.count()).select_from(UsageEvent).where(*filters, UsageEvent.employee_id == employee_uuid)
        ) or 0
    )
    global_count = int(session.scalar(select(func.count()).select_from(UsageEvent).where(*filters)) or 0)
    return emp_count < max(0, int(per_employee_limit)) and global_count < max(0, int(global_daily_limit))


def record_memory_api_usage(
    session: Session,
    *,
    employee_id: str | uuid.UUID,
    operation: str,
    status: str = "success",
    now: datetime | None = None,
) -> None:
    """Record a content-free operation counter; Mem0-managed token totals remain unknown."""
    employee_uuid = employee_id if isinstance(employee_id, uuid.UUID) else uuid.UUID(str(employee_id))
    safe_operation = "".join(ch for ch in str(operation).lower() if ch.isalnum() or ch in {"_", "-"})
    if not safe_operation:
        raise ValueError("Memory API operation must be non-empty.")
    if status not in {"success", "error", "rate_limited", "timeout"}:
        raise ValueError("Unsupported memory API usage status.")
    current = now or datetime.now(timezone.utc)
    current = current.replace(tzinfo=timezone.utc) if current.tzinfo is None else current.astimezone(timezone.utc)
    session.add(
        UsageEvent(
            employee_id=employee_uuid,
            conversation_id=None,
            message_id=None,
            provider="gemini",
            model_name=f"memory:{safe_operation}"[:128],
            input_tokens=None,
            output_tokens=None,
            latency_ms=0,
            status=status,
            created_at=current,
        )
    )

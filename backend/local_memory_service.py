"""Local-only permanent employee memory stored in each employee's tenant database.

No hosted LLM, embedding API, vector service, or network request is used here.
"""

from __future__ import annotations

from datetime import datetime
import re
import uuid
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.memory_service import (
    MemoryItem,
    _profile_fact_category,
    contains_sensitive_secret,
    resolve_current_date_iso,
    should_consider_for_memory,
)
from backend.tenant_models import TenantPermanentMemory


_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_GENERAL_RECALL_RE = re.compile(
    r"\b(?:remember|recall|earlier|previous|what\s+did\s+i\s+(?:tell|say|mention)|"
    r"what\s+have\s+i\s+(?:told|said|mentioned)|(?:know|remember)\s+about\s+me|"
    r"can\s+you\s+(?:say|tell)\s+about\s+me|can\s+you\s+tell\s+me\s+about\s+myself|tell\s+me\s+about\s+myself|"
    r"what\s+(?:is|are)\s+my\s+(?:name|age|date\s+of\s+birth|dob|birthday|role|job|team|department|manager|preferences?))\b",
    re.IGNORECASE,
)
_STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can",
    "could", "did", "do", "does", "for", "from", "had", "has", "have", "how",
    "i", "in", "is", "it", "me", "my", "of", "on", "or", "our", "please",
    "the", "their", "them", "then", "there", "they", "this", "to", "was",
    "we", "were", "what", "when", "where", "which", "who", "will", "with",
    "would", "you", "your", "about", "tell", "say", "said", "mention",
    "mentioned", "earlier", "previous", "remember", "recall",
})


def _tokens(value: str) -> set[str]:
    tokens: set[str] = set()
    for raw in _TOKEN_RE.findall((value or "").casefold()):
        if raw in _STOP_WORDS or len(raw) < 2:
            continue
        if raw.endswith("ies") and len(raw) > 4:
            raw = raw[:-3] + "y"
        elif raw.endswith("s") and not raw.endswith(("ss", "us")) and len(raw) > 3:
            raw = raw[:-1]
        if raw == "preference":
            raw = "prefer"
        tokens.add(raw)
    return tokens


def _employee_uuid(employee_id: str | uuid.UUID) -> uuid.UUID:
    try:
        return uuid.UUID(str(employee_id).strip())
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError("employee_id must be a valid authenticated employee UUID.") from exc


def _memory_uuid(memory_id: str | uuid.UUID) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(memory_id).strip())
    except (ValueError, AttributeError, TypeError):
        return None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _to_item(row: TenantPermanentMemory, score: float | None = None) -> MemoryItem:
    return MemoryItem(
        id=str(row.id),
        memory=row.memory_content,
        score=score,
        recorded_date=row.recorded_date,
        created_at=_iso(row.created_at),
        updated_at=_iso(row.updated_at),
    )


def _conversation_uuid(value: str | uuid.UUID | None) -> uuid.UUID | None:
    if value is None or not str(value).strip():
        return None
    try:
        return uuid.UUID(str(value).strip())
    except (ValueError, AttributeError, TypeError):
        return None


class LocalTenantEmployeeMemoryService:
    """Keyword-ranked permanent memory using only the employee's isolated tenant SQL database."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        default_top_k: int = 5,
        default_min_score: float = 0.35,
    ) -> None:
        self._session_factory = session_factory
        self._default_top_k = max(1, int(default_top_k))
        self._default_min_score = max(0.0, min(1.0, float(default_min_score)))

    def search_memories(
        self,
        *,
        employee_id: str,
        query: str,
        limit: int | None = None,
        min_score: float | None = None,
    ) -> list[MemoryItem]:
        """Search only this tenant's permanent memories using deterministic local keyword scoring."""
        eid = _employee_uuid(employee_id)
        cleaned_query = " ".join((query or "").split()).strip()
        if not cleaned_query:
            return []
        top_k = max(1, min(int(limit if limit is not None else self._default_top_k), 100))
        threshold = float(min_score if min_score is not None else self._default_min_score)
        query_tokens = _tokens(cleaned_query)
        general_recall = bool(_GENERAL_RECALL_RE.search(cleaned_query))

        with self._session_factory() as session:
            rows = list(
                session.scalars(
                    select(TenantPermanentMemory)
                    .where(TenantPermanentMemory.employee_id == eid)
                    .order_by(TenantPermanentMemory.updated_at.desc(), TenantPermanentMemory.created_at.desc())
                    .limit(250)
                ).all()
            )

        overlap_counts = [len(query_tokens & _tokens(row.memory_content)) for row in rows]
        has_any_overlap = any(overlap_counts)
        scored: list[tuple[float, datetime, MemoryItem]] = []
        include_core_profile = bool(
            re.search(r"\b(?:name|age|date\s+of\s+birth|dob|birthday|employer|company|location|city)\b", cleaned_query, re.IGNORECASE)
        )
        for row, overlap in zip(rows, overlap_counts):
            if query_tokens and overlap:
                score = min(1.0, 0.5 + 0.5 * overlap / len(query_tokens))
            elif general_recall and (
                not has_any_overlap
                or (
                    include_core_profile
                    and row.profile_key in {"name", "age", "date_of_birth", "role", "employer", "team", "department", "manager", "location"}
                )
            ):
                # Multi-field profile questions should retrieve the complete profile, even when
                # the query names only some fields (for example, "my name and age" also returns DOB).
                score = 0.4
            else:
                continue
            if score >= threshold:
                scored.append((score, row.updated_at, _to_item(row, score)))

        scored.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
        return [entry[2] for entry in scored[:top_k]]

    def list_permanent_memories(self, *, employee_id: str, limit: int = 50) -> list[MemoryItem]:
        eid = _employee_uuid(employee_id)
        top_k = max(1, min(int(limit), 100))
        with self._session_factory() as session:
            rows = session.scalars(
                select(TenantPermanentMemory)
                .where(TenantPermanentMemory.employee_id == eid)
                .order_by(TenantPermanentMemory.updated_at.desc(), TenantPermanentMemory.created_at.desc())
                .limit(top_k)
            ).all()
            return [_to_item(row) for row in rows]

    def get_permanent_memory(self, *, employee_id: str, memory_id: str) -> MemoryItem | None:
        eid = _employee_uuid(employee_id)
        mid = _memory_uuid(memory_id)
        if mid is None:
            return None
        with self._session_factory() as session:
            row = session.scalar(
                select(TenantPermanentMemory).where(
                    TenantPermanentMemory.id == mid,
                    TenantPermanentMemory.employee_id == eid,
                )
            )
            return _to_item(row) if row is not None else None

    def _save(
        self,
        *,
        employee_id: str,
        content: str,
        current_date_iso: str | None,
        source: str,
        conversation_id: str | uuid.UUID | None = None,
    ) -> MemoryItem:
        eid = _employee_uuid(employee_id)
        cleaned = " ".join((content or "").split()).strip()
        if not cleaned:
            raise ValueError("Memory content cannot be empty.")
        if contains_sensitive_secret(cleaned):
            raise ValueError("Sensitive credentials or secrets cannot be stored in memory.")
        category = _profile_fact_category(cleaned)
        date_iso = resolve_current_date_iso(current_date_iso)
        conversation_uuid = _conversation_uuid(conversation_id)

        with self._session_factory() as session:
            row = None
            if category:
                row = session.scalar(
                    select(TenantPermanentMemory).where(
                        TenantPermanentMemory.employee_id == eid,
                        TenantPermanentMemory.profile_key == category,
                    )
                )
            if row is None:
                row = session.scalar(
                    select(TenantPermanentMemory).where(
                        TenantPermanentMemory.employee_id == eid,
                        func.lower(TenantPermanentMemory.memory_content) == cleaned.casefold(),
                    )
                )
            if row is None:
                row = TenantPermanentMemory(
                    employee_id=eid,
                    memory_content=cleaned,
                    profile_key=category,
                    source=source,
                    source_conversation_id=conversation_uuid,
                    recorded_date=date_iso,
                    extra_metadata={"source": source, "recorded_date": date_iso},
                )
                session.add(row)
            else:
                row.memory_content = cleaned
                row.profile_key = category
                row.source = source
                row.source_conversation_id = conversation_uuid
                row.recorded_date = date_iso
                row.extra_metadata = {"source": source, "recorded_date": date_iso}
            session.commit()
            session.refresh(row)
            return _to_item(row)

    def add_permanent_memory_explicit(
        self,
        *,
        employee_id: str,
        content: str,
        current_date_iso: str | None = None,
        infer: bool = False,
    ) -> MemoryItem | None:
        """Save an employee-explicit permanent fact locally; infer is ignored and never calls an LLM."""
        return self._save(
            employee_id=employee_id,
            content=content,
            current_date_iso=current_date_iso,
            source="explicit_api",
        )

    def add_user_memories(
        self,
        *,
        employee_id: str,
        user_message: str,
        current_date_iso: str | None = None,
        conversation_id: str | None = None,
        infer: bool = False,
        skip_prefilter: bool = False,
    ) -> list[str]:
        """Save deterministic, explicitly stated employee facts locally; no LLM extraction is performed."""
        cleaned = " ".join((user_message or "").split()).strip()
        if not cleaned or contains_sensitive_secret(cleaned):
            return []
        if not skip_prefilter and not should_consider_for_memory(cleaned):
            return []
        item = self._save(
            employee_id=employee_id,
            content=cleaned,
            current_date_iso=current_date_iso,
            source="employee_chat",
            conversation_id=conversation_id,
        )
        return [item.memory]

    def update_permanent_memory(
        self,
        *,
        employee_id: str,
        memory_id: str,
        text: str,
    ) -> MemoryItem | None:
        eid = _employee_uuid(employee_id)
        mid = _memory_uuid(memory_id)
        cleaned = " ".join((text or "").split()).strip()
        if mid is None:
            return None
        if not cleaned:
            raise ValueError("Memory content cannot be empty.")
        if contains_sensitive_secret(cleaned):
            raise ValueError("Sensitive credentials or secrets cannot be stored in memory.")
        category = _profile_fact_category(cleaned)
        with self._session_factory() as session:
            row = session.scalar(
                select(TenantPermanentMemory).where(
                    TenantPermanentMemory.id == mid,
                    TenantPermanentMemory.employee_id == eid,
                )
            )
            if row is None:
                return None
            if category:
                duplicate = session.scalar(
                    select(TenantPermanentMemory).where(
                        TenantPermanentMemory.employee_id == eid,
                        TenantPermanentMemory.profile_key == category,
                        TenantPermanentMemory.id != mid,
                    )
                )
                if duplicate is not None:
                    session.delete(duplicate)
            row.memory_content = cleaned
            row.profile_key = category
            row.recorded_date = resolve_current_date_iso()
            row.extra_metadata = {**(row.extra_metadata or {}), "updated_manually": True}
            session.commit()
            session.refresh(row)
            return _to_item(row)

    def delete_permanent_memory(self, *, employee_id: str, memory_id: str) -> bool:
        eid = _employee_uuid(employee_id)
        mid = _memory_uuid(memory_id)
        if mid is None:
            return False
        with self._session_factory() as session:
            row = session.scalar(
                select(TenantPermanentMemory).where(
                    TenantPermanentMemory.id == mid,
                    TenantPermanentMemory.employee_id == eid,
                )
            )
            if row is None:
                return False
            session.delete(row)
            session.commit()
            return True

    def close(self) -> None:
        """No external connections are owned by this service."""
        return None

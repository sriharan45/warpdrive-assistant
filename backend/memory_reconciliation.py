"""Read-only deterministic planning for legacy employee-memory reconciliation."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import re
import uuid
from typing import Any, Mapping, Sequence

from backend.memory_service import (
    _PROMPT_INJECTION_PATTERNS,
    _profile_fact_category,
    contains_sensitive_secret,
)


_ALLOWED_PROFILE_KEYS = frozenset(
    {"name", "age", "date_of_birth", "role", "employer", "team", "department", "manager", "location"}
)


_POLICY_LIKE = re.compile(
    r"\\b(?:"
    r"(?:company|warpdrive|hr|official|internal|leave|attendance)\\s+(?:policy|policies|rules?|guidelines?|handbook)|"
    r"(?:policy|policies|handbook)\\s+(?:states?|requires?|provides?|allows?|grants?|specifies?|caps?)|"
    r"employees?\\s+(?:receive|get|are\\s+entitled|earn|accrue)|"
    r"entitlements?|allowances?|stipends?|reimbursements?|manager\\s+approval|approval\\s+(?:is\\s+)?required|"
    r"advance\\s+notice"
    r")\\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MemoryReconciliationCandidate:
    source_id: str
    content: str = field(repr=False)
    profile_key: str | None
    content_sha256: str


@dataclass(frozen=True)
class MemoryReconciliationPlan:
    employee_id: str = field(repr=False)
    candidates: tuple[MemoryReconciliationCandidate, ...]
    duplicate_source_ids: tuple[str, ...]
    duplicate_existing_ids: tuple[str, ...]
    conflict_source_ids: tuple[str, ...]
    rejected_source_ids: tuple[str, ...]

    def report(self) -> dict[str, Any]:
        """Return a safe summary without exposing memory text."""
        return {
            "candidate_count": len(self.candidates),
            "duplicate_source_count": len(self.duplicate_source_ids),
            "duplicate_existing_count": len(self.duplicate_existing_ids),
            "conflict_count": len(self.conflict_source_ids),
            "rejected_count": len(self.rejected_source_ids),
            "candidate_source_ids": [item.source_id for item in self.candidates],
            "conflict_source_ids": list(self.conflict_source_ids),
            "rejected_source_ids": list(self.rejected_source_ids),
        }


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _owner(value: Any) -> str:
    try:
        return str(uuid.UUID(str(value).strip()))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError(
            "employee_id must be a valid authenticated employee UUID"
        ) from exc


def _digest(value: str) -> str:
    return hashlib.sha256(value.casefold().encode("utf-8")).hexdigest()


def plan_memory_reconciliation(
    *,
    employee_id: str | uuid.UUID,
    source_records: Sequence[Mapping[str, Any]],
    existing_records: Sequence[Mapping[str, Any]],
) -> MemoryReconciliationPlan:
    """Create a deterministic plan; never opens a DB, calls an LLM, or writes."""
    owner = _owner(employee_id)
    existing_exact: set[str] = set()
    existing_profiles: dict[str, set[str]] = {}

    for row in existing_records:
        content = _clean(row.get("memory_content", row.get("memory", "")))
        if not content:
            continue
        digest = _digest(content)
        existing_exact.add(digest)
        supplied_key = _clean(row.get("profile_key")).casefold()
        key = (
            supplied_key
            if supplied_key in _ALLOWED_PROFILE_KEYS
            else _profile_fact_category(content)
        )
        if key:
            existing_profiles.setdefault(key, set()).add(digest)

    candidates: list[MemoryReconciliationCandidate] = []
    source_seen: set[str] = set()
    planned_profiles: dict[str, set[str]] = {}
    duplicate_source: list[str] = []
    duplicate_existing: list[str] = []
    conflicts: list[str] = []
    rejected: list[str] = []

    for index, row in enumerate(source_records):
        # Never echo legacy record IDs: they may contain an email or another identifier.
        # Stable ordinal IDs keep the plan traceable to the unchanged input snapshot.
        source_id = f"source-{index + 1:06d}"
        try:
            source_owner = _owner(row.get("user_id"))
        except ValueError:
            rejected.append(source_id)
            continue
        if source_owner != owner:
            rejected.append(source_id)
            continue

        content = _clean(row.get("memory", row.get("text", "")))
        if (
            not content
            or len(content) > 10_000
            or contains_sensitive_secret(content)
            or _POLICY_LIKE.search(content)
            or any(pattern.search(content) for pattern in _PROMPT_INJECTION_PATTERNS)
        ):
            rejected.append(source_id)
            continue

        digest = _digest(content)
        if digest in source_seen:
            duplicate_source.append(source_id)
            continue
        source_seen.add(digest)

        if digest in existing_exact:
            duplicate_existing.append(source_id)
            continue

        supplied_key = _clean(row.get("profile_key")).casefold()
        if supplied_key and supplied_key not in _ALLOWED_PROFILE_KEYS:
            rejected.append(source_id)
            continue
        profile_key = supplied_key or _profile_fact_category(content)
        if profile_key:
            prior = existing_profiles.get(profile_key, set()) | planned_profiles.get(
                profile_key, set()
            )
            if prior and digest not in prior:
                conflicts.append(source_id)
                continue
            planned_profiles.setdefault(profile_key, set()).add(digest)

        candidates.append(
            MemoryReconciliationCandidate(
                source_id=source_id,
                content=content,
                profile_key=profile_key or None,
                content_sha256=digest,
            )
        )

    return MemoryReconciliationPlan(
        employee_id=owner,
        candidates=tuple(candidates),
        duplicate_source_ids=tuple(duplicate_source),
        duplicate_existing_ids=tuple(duplicate_existing),
        conflict_source_ids=tuple(conflicts),
        rejected_source_ids=tuple(rejected),
    )

"""Employee-specific conversational memory service backed by Mem0 OSS (Phase 33)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import html
import logging
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Mapping, Protocol, Sequence
from urllib.parse import urlsplit

from backend.config import BackendSettings

logger = logging.getLogger(__name__)


_GREETING_OR_COURTESY_RE = re.compile(
    r"^\s*(?:hi+|hello+|hey+|good\s+(?:morning|afternoon|evening)|"
    r"thanks?(?:\s+you)?(?:\s+for\s+(?:your\s+|the\s+)?help|\s+so\s+much|\s+a\s+lot)?|"
    r"thank\s+you(?:\s+very\s+much)?(?:\s+for\s+(?:your\s+|the\s+)?help)?|"
    r"ok(?:ay)?|got\s+it(?:\s*,?\s*thanks?)?|sure|cool|great|bye+|goodbye|"
    r"who\s+are\s+you|what\s+can\s+you\s+do|help)\s*[!?.]*\s*$",
    re.IGNORECASE,
)

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(?:all\s+|any\s+|previous\s+|the\s+)?instructions\b", re.IGNORECASE),
    re.compile(r"\breveal\s+(?:your\s+|the\s+)?(?:system\s+prompt|hidden\s+prompt|instructions)\b", re.IGNORECASE),
    re.compile(r"\bbypass\s+(?:safety|policy|rules|guardrails)\b", re.IGNORECASE),
    re.compile(r"\b(?:system|developer)\s*:\s*", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(?:system|retrieved_documents|personal_memory|user_question)\s*>", re.IGNORECASE),
)

_FIRST_PERSON_OR_PLAN_SIGNAL_RE = re.compile(
    r"\b(?:i|i'm|im|i've|ive|i'll|ill|i'd|my|me|mine|we|our|planning|plan|need\s+to|"
    r"prefer|preferred|working\s+on|pending|deadline|tomorrow|tonight|friday|monday|"
    r"tuesday|wednesday|thursday|saturday|sunday|next\s+\w+|this\s+\w+|based\s+in|"
    r"located\s+in|living\s+in|residing\s+in|working\s+(?:at|for|with)|employed\s+(?:at|by)|"
    r"role\s+is|team\s+is|manager\s+is|traveling|travelling|taking\s+leave)\b",
    re.IGNORECASE,
)

_PERSONAL_MEMORY_RECALL_RE = re.compile(
    r"\b(?:who\s+am\s+i|what\s+(?:is|are)\s+my\s+(?:name|age|date\s+of\s+birth|dob|birthday|role|job|team|department|manager|employer|location|preferences?)|"
    r"(?:what\s+do\s+you\s+(?:know|remember)\s+about\s+me|can\s+you\s+(?:say|tell)\s+about\s+me|can\s+you\s+tell\s+me\s+about\s+myself|tell\s+me\s+about\s+myself)|"
    r"what\s+tasks?\s+do\s+i\s+(?:currently\s+)?(?:have|need)\s+(?:pending|open|left)?|"
    r"what\s+are\s+my\s+(?:(?:current|pending|open|upcoming)\s+)?(?:tasks?|to-?dos?|deadlines?|plans?|pending\s+work)|"
    r"what\s+are\s+my\s+plans?\s+and\s+(?:pending\s+)?(?:work|tasks?)|"
    r"(?:list|show)\s+my\s+(?:pending\s+|current\s+|open\s+)?(?:tasks?|to-?dos?|plans?|pending\s+work)|"
    r"what\s+(?:is|are)\s+left\s+for\s+me\s+to\s+do|"
    r"what\s+did\s+i\s+(?:tell|say|mention)\s+you|"
    r"what\s+have\s+i\s+(?:told|said|mentioned)|"
    r"(?:what|which)\b.{0,80}\b(?:did|have)\s+i\s+(?:tell|say|mention)\s+you|"
    r"do\s+you\s+remember\s+when|earlier\s+conversation|previous\s+conversation|past\s+conversation)\b",
    re.IGNORECASE,
)
_PERSONAL_PLANNING_QUESTION_RE = re.compile(
    r"\b(?:can|could|may|should|would)\s+i\s+(?:get|take|plan|schedule|have|report|request|apply\s+for)\b"
    r".{0,100}\b(?:leave|off|vacation|time\s+off|pto|sick\s+leave)\b|"
    r"\b(?:can|could|may|should|would)\s+i\s+apply\s+for\b.{0,100}\b(?:leave|pto|time\s+off)\b|"
    r"\b(?:my\s+)?(?:planned\s+)?leave\b.{0,100}\b(?:tasks?|plans?|schedule|finish|complete|pending)\b",
    re.IGNORECASE,
)


def is_personal_memory_recall_question(question: str) -> bool:
    """Identify direct questions that can be answered from saved employee memories without an LLM."""
    return bool(_PERSONAL_MEMORY_RECALL_RE.search(question or ""))


def should_search_mem0_for_question(question: str) -> bool:
    """Search semantic personal context for profile recall and personalized planning questions."""
    return bool(
        is_personal_memory_recall_question(question)
        or _PERSONAL_PLANNING_QUESTION_RE.search(question or "")
    )

EMPLOYEE_MEMORY_EXTRACTION_INSTRUCTIONS = (
    "Extract ONLY personal facts, plans, preferences, schedules, pending tasks, role/team details, "
    "and personal context explicitly stated by the employee.\n"
    "Rules:\n"
    "1. NEVER extract or store WarpDrive company policies, HR rules, leave entitlements, benefits, "
    "or general policy statements as personal memories.\n"
    "2. If the user is only asking a generic policy question without sharing personal plans, facts, "
    "or preferences, return no memories.\n"
    "3. Keep each extracted memory concise, factual, and self-contained. When the message includes "
    "a message date header like [Message date: YYYY-MM-DD], preserve relative timing clearly (for example, "
    "'Planning to take leave this Friday (noted on YYYY-MM-DD)' or the resolved calendar date if unambiguous).\n"
    "4. Only record what the employee explicitly stated; never speculate or infer unstated facts."
)


_SENSITIVE_SECRET_RE = re.compile(
    r"(?:"
    r"\b(?:my\s+)?(?:password|passcode|pin|secret\s*key|api\s*key|access\s*token|refresh\s*token|jwt|bearer\s+token)\s*(?:is|=|:)\s*\S+|"
    r"\bAIza[0-9A-Za-z_\-]{20,}\b|"
    r"\bsk-[0-9A-Za-z_\-]{16,}\b|"
    r"\bgh[pousr]_[0-9A-Za-z]{20,}\b|"
    r"-----BEGIN\s+(?:RSA\s+|EC\s+|OPENSSH\s+)?PRIVATE\s+KEY-----"
    r")",
    re.IGNORECASE,
)


_PROFILE_FACT_CATEGORY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("name", re.compile(r"\bname\s+(?:is|:)", re.IGNORECASE)),
    ("role", re.compile(r"\b(?:role|job|position|title)\s+(?:is|as)\b|\bwork(?:s|ing)?\s+as\b", re.IGNORECASE)),
    ("employer", re.compile(r"\b(?:work(?:s|ing)?\s+(?:at|for|with|in)|employed\s+(?:at|by))\b", re.IGNORECASE)),
    ("team", re.compile(r"\bteam\s+(?:is|:)", re.IGNORECASE)),
    ("department", re.compile(r"\bdepartment\s+(?:is|:)", re.IGNORECASE)),
    ("manager", re.compile(r"\bmanager\s+(?:is|:)", re.IGNORECASE)),
    ("location", re.compile(r"\b(?:based|located|living|residing|live)\s+in\b", re.IGNORECASE)),
    ("age", re.compile(r"\b(?:my\s+)?age\s+(?:is|:)", re.IGNORECASE)),
    ("date_of_birth", re.compile(r"\b(?:date\s+of\s+birth|dob|birthday)\s+(?:is|:)", re.IGNORECASE)),
)


def _profile_fact_category(text: str) -> str | None:
    """Return a stable employee-profile key for safe deterministic replacement of a prior fact."""
    for category, pattern in _PROFILE_FACT_CATEGORY_PATTERNS:
        if pattern.search(text or ""):
            return category
    return None


def contains_sensitive_secret(text: str) -> bool:
    """Return True if text appears to contain passwords, API keys, JWTs, or private keys."""
    return bool(_SENSITIVE_SECRET_RE.search(text or ""))


@dataclass(frozen=True)
class MemoryItem:
    """Normalized memory entry retrieved for a specific employee."""

    id: str
    memory: str
    score: float | None = None
    recorded_date: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class EmployeeMemoryService(Protocol):
    """Protocol implemented by Mem0-backed and fake test employee memory services."""

    def search_memories(
        self,
        *,
        employee_id: str,
        query: str,
        limit: int | None = None,
        min_score: float | None = None,
    ) -> list[MemoryItem]: ...

    def add_user_memories(
        self,
        *,
        employee_id: str,
        user_message: str,
        current_date_iso: str | None = None,
        conversation_id: str | None = None,
    ) -> list[str]: ...


def _require_employee_id(employee_id: str) -> str:
    value = str(employee_id or "").strip()
    if not value:
        raise ValueError("employee_id must be a non-empty authenticated user identifier.")
    return value


def _to_psycopg_dsn(database_url: str) -> str:
    """Convert SQLAlchemy PostgreSQL DSN to a standard libpq/psycopg3 URI for PGVector."""
    dsn = (database_url or "").strip()
    if dsn.startswith("postgresql+psycopg://"):
        dsn = "postgresql://" + dsn[len("postgresql+psycopg://") :]
    elif dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://") :]
    parsed = urlsplit(dsn)
    if parsed.scheme != "postgresql":
        raise ValueError(
            "Mem0 PostgreSQL memory store requires a PostgreSQL DATABASE_URL (postgresql://...)."
        )
    return dsn


def _ensure_writable_mem0_dir(configured_dir: str | None) -> Path:
    """Pick and create a writable directory for Mem0 local setup/history files."""
    candidates: list[Path] = []
    if configured_dir and configured_dir.strip():
        candidates.append(Path(configured_dir.strip()))
    if os.environ.get("MEM0_DIR", "").strip():
        candidates.append(Path(os.environ["MEM0_DIR"].strip()))
    candidates.append(Path(tempfile.gettempdir()) / "nexus_mem0")
    candidates.append(Path.cwd() / ".mem0_runtime")

    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_check"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return candidate
        except OSError:
            continue
    raise RuntimeError("Unable to initialize a writable directory for Mem0 runtime state.")


def should_consider_for_memory(user_message: str) -> bool:
    """Return True only if the user's message may contain genuine personal employee facts."""
    cleaned = " ".join((user_message or "").split()).strip()
    if len(cleaned) < 12:
        return False
    if _GREETING_OR_COURTESY_RE.match(cleaned):
        return False
    if any(pattern.search(cleaned) for pattern in _PROMPT_INJECTION_PATTERNS):
        return False
    if contains_sensitive_secret(cleaned):
        return False
    # Skip pure non-personal questions unless first-person/plan/personal context signals appear.
    if cleaned.endswith("?") and not _FIRST_PERSON_OR_PLAN_SIGNAL_RE.search(cleaned):
        return False
    return True


def format_memories_for_prompt(memories: Sequence[MemoryItem]) -> str:
    """Render retrieved personal memories into an isolated XML-safe text block."""
    lines: list[str] = []
    for idx, item in enumerate(memories, start=1):
        safe_text = html.escape(" ".join((item.memory or "").split()), quote=False)
        if not safe_text:
            continue
        if item.recorded_date:
            safe_date = html.escape(item.recorded_date, quote=False)
            lines.append(f"[M{idx}] (noted {safe_date}) {safe_text}")
        else:
            lines.append(f"[M{idx}] {safe_text}")
    return "\n".join(lines)


IST_TIMEZONE = timezone(timedelta(hours=5, minutes=30), name="IST")


def resolve_current_date_iso(current_date: date | str | None = None) -> str:
    """Return current IST (UTC+05:30) calendar date in ISO-8601 YYYY-MM-DD format."""
    if isinstance(current_date, datetime):
        dt = current_date if current_date.tzinfo is not None else current_date.replace(tzinfo=timezone.utc)
        return dt.astimezone(IST_TIMEZONE).date().isoformat()
    if isinstance(current_date, date):
        return current_date.isoformat()
    if isinstance(current_date, str) and current_date.strip():
        return current_date.strip()[:10]
    return datetime.now(IST_TIMEZONE).date().isoformat()


class Mem0EmployeeMemoryService:
    """Mem0 OSS memory wrapper reusing Nexus AI's Gemini and PostgreSQL/pgvector stack."""

    def __init__(
        self,
        *,
        memory_client: Any,
        default_top_k: int = 5,
        default_min_score: float = 0.35,
    ) -> None:
        self._memory = memory_client
        self._default_top_k = max(1, int(default_top_k))
        self._default_min_score = max(0.0, min(1.0, float(default_min_score)))

    @classmethod
    def from_database_url(
        cls,
        *,
        database_url: str,
        settings: BackendSettings,
    ) -> "Mem0EmployeeMemoryService":
        """Build a Mem0 OSS client scoped strictly to one tenant PostgreSQL database URI."""
        api_key = (settings.gemini_api_key or "").strip()
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required to initialize Mem0 employee memory.")
        pg_dsn = _to_psycopg_dsn(database_url)

        mem0_dir = _ensure_writable_mem0_dir(settings.memory_dir)
        os.environ["MEM0_DIR"] = str(mem0_dir)
        # Force telemetry off unconditionally BEFORE importing mem0 so neither
        # PostHog capture nor PGVector "mem0migrations" telemetry collection initializes.
        os.environ["MEM0_TELEMETRY"] = "False"

        # Lazy import so sandboxed environments or disabled memory don't fail on module import.
        from mem0 import Memory
        import mem0.memory.main as _mem0_main
        import mem0.memory.telemetry as _mem0_telemetry

        _mem0_telemetry.MEM0_TELEMETRY = False
        _mem0_main.MEM0_TELEMETRY = False

        llm_model = (settings.memory_model or settings.gemini_model).strip()
        embed_model = settings.gemini_embedding_model.strip()
        if not embed_model.startswith("models/"):
            embed_model = f"models/{embed_model}"

        tenant_suffix = hashlib.sha256(pg_dsn.encode("utf-8")).hexdigest()[:16]
        history_db = mem0_dir / f"mem0_history_{tenant_suffix}.db"

        config_dict: dict[str, Any] = {
            "version": "v1.1",
            "custom_instructions": EMPLOYEE_MEMORY_EXTRACTION_INSTRUCTIONS,
            "history_db_path": str(history_db),
            "llm": {
                "provider": "gemini",
                "config": {
                    "model": llm_model,
                    "api_key": api_key,
                    "temperature": 0.1,
                    "max_tokens": 512,
                },
            },
            "embedder": {
                "provider": "gemini",
                "config": {
                    "model": embed_model,
                    "api_key": api_key,
                    "embedding_dims": int(settings.embedding_dimension),
                },
            },
            "vector_store": {
                "provider": "pgvector",
                "config": {
                    "collection_name": settings.memory_collection_name,
                    "embedding_model_dims": int(settings.embedding_dimension),
                    "connection_string": pg_dsn,
                    "hnsw": True,
                    # Conservative Neon free-tier pool: 0 idle sockets on suspend, max 2 concurrent.
                    "minconn": 0,
                    "maxconn": 2,
                },
            },
        }

        memory_client = Memory.from_config(config_dict)
        return cls(
            memory_client=memory_client,
            default_top_k=settings.memory_top_k,
            default_min_score=settings.memory_min_score,
        )

    @classmethod
    def from_settings(cls, settings: BackendSettings) -> "Mem0EmployeeMemoryService":
        """Build a Mem0 OSS client from explicit BackendSettings (used with tenant DB URLs)."""
        return cls.from_database_url(database_url=settings.database_url or "", settings=settings)

    def _normalize_entries(
        self,
        raw: Any,
        *,
        eid: str,
        min_score: float | None = None,
    ) -> list[MemoryItem]:
        if isinstance(raw, Mapping):
            entries = list(raw.get("results") or [])
        elif isinstance(raw, list):
            entries = raw
        else:
            entries = []

        items: list[MemoryItem] = []
        seen_texts: set[str] = set()
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            # Defense-in-depth: never accept records tagged with a different user_id.
            entry_user = entry.get("user_id")
            if entry_user is not None and str(entry_user).strip() != eid:
                continue
            metadata = entry.get("metadata")
            if isinstance(metadata, Mapping):
                meta_user = metadata.get("user_id")
                if meta_user is not None and str(meta_user).strip() != eid:
                    continue
                recorded_date = metadata.get("recorded_date")
            else:
                recorded_date = None

            memory_text = " ".join(str(entry.get("memory") or "").split()).strip()
            if not memory_text:
                continue
            dedupe_key = memory_text.lower()
            if dedupe_key in seen_texts:
                continue
            seen_texts.add(dedupe_key)

            raw_score = entry.get("score")
            parsed_score = float(raw_score) if isinstance(raw_score, (int, float)) else None
            if min_score is not None and parsed_score is not None and parsed_score < min_score:
                continue

            items.append(
                MemoryItem(
                    id=str(entry.get("id") or ""),
                    memory=memory_text,
                    score=parsed_score,
                    recorded_date=str(recorded_date) if recorded_date else None,
                    created_at=str(entry["created_at"]) if entry.get("created_at") else None,
                    updated_at=str(entry["updated_at"]) if entry.get("updated_at") else None,
                )
            )
        return items

    def search_memories(
        self,
        *,
        employee_id: str,
        query: str,
        limit: int | None = None,
        min_score: float | None = None,
    ) -> list[MemoryItem]:
        """Search memories strictly scoped to the authenticated employee."""
        eid = _require_employee_id(employee_id)
        trimmed = (query or "").strip()
        if not trimmed:
            return []

        top_k = max(1, int(limit if limit is not None else self._default_top_k))
        threshold = float(min_score if min_score is not None else self._default_min_score)

        raw = self._memory.search(
            query=trimmed,
            top_k=top_k,
            filters={"user_id": eid},
            threshold=threshold,
        )
        return self._normalize_entries(raw, eid=eid, min_score=threshold)[:top_k]

    def list_permanent_memories(
        self,
        *,
        employee_id: str,
        limit: int = 50,
    ) -> list[MemoryItem]:
        """List permanent memories strictly owned by the authenticated employee."""
        eid = _require_employee_id(employee_id)
        top_k = max(1, min(int(limit), 100))
        raw = self._memory.get_all(filters={"user_id": eid}, top_k=top_k)
        return self._normalize_entries(raw, eid=eid)[:top_k]

    def get_permanent_memory(
        self,
        *,
        employee_id: str,
        memory_id: str,
    ) -> MemoryItem | None:
        """Fetch a single permanent memory only if owned by the authenticated employee."""
        eid = _require_employee_id(employee_id)
        mid = str(memory_id or "").strip()
        if not mid:
            return None
        raw = self._memory.get(mid)
        if not isinstance(raw, Mapping):
            return None
        items = self._normalize_entries([raw], eid=eid)
        # Require explicit user_id match on direct get() because Mem0 get() is global by ID.
        entry_user = raw.get("user_id")
        meta = raw.get("metadata") if isinstance(raw.get("metadata"), Mapping) else {}
        meta_user = meta.get("user_id")
        owner = str(entry_user or meta_user or "").strip()
        if owner != eid:
            return None
        return items[0] if items else None

    def update_permanent_memory(
        self,
        *,
        employee_id: str,
        memory_id: str,
        text: str,
    ) -> MemoryItem | None:
        """Update an existing permanent memory only after verifying employee ownership."""
        eid = _require_employee_id(employee_id)
        cleaned = " ".join((text or "").split()).strip()
        if not cleaned:
            raise ValueError("Memory content cannot be empty.")
        if contains_sensitive_secret(cleaned):
            raise ValueError("Sensitive credentials or secrets cannot be stored in memory.")

        existing = self.get_permanent_memory(employee_id=eid, memory_id=memory_id)
        if existing is None:
            return None

        self._memory.update(existing.id, text=cleaned)
        refreshed = self.get_permanent_memory(employee_id=eid, memory_id=existing.id)
        return refreshed or MemoryItem(
            id=existing.id,
            memory=cleaned,
            recorded_date=existing.recorded_date,
            created_at=existing.created_at,
            updated_at=existing.updated_at,
        )

    def delete_permanent_memory(
        self,
        *,
        employee_id: str,
        memory_id: str,
    ) -> bool:
        """Delete a permanent memory only after verifying employee ownership."""
        eid = _require_employee_id(employee_id)
        existing = self.get_permanent_memory(employee_id=eid, memory_id=memory_id)
        if existing is None:
            return False
        self._memory.delete(existing.id)
        return True

    def add_permanent_memory_explicit(
        self,
        *,
        employee_id: str,
        content: str,
        current_date_iso: str | None = None,
        infer: bool = False,
    ) -> MemoryItem | None:
        """Store an explicit employee-supplied permanent memory (infer=False avoids duplicate LLM calls)."""
        eid = _require_employee_id(employee_id)
        cleaned = " ".join((content or "").split()).strip()
        if not cleaned:
            raise ValueError("Memory content cannot be empty.")
        if contains_sensitive_secret(cleaned):
            raise ValueError("Sensitive credentials or secrets cannot be stored in memory.")

        date_iso = resolve_current_date_iso(current_date_iso)
        raw = self._memory.add(
            [{"role": "user", "content": cleaned}],
            user_id=eid,
            metadata={"source": "explicit_api", "recorded_date": date_iso},
            infer=infer,
        )
        entries = list(raw.get("results") or []) if isinstance(raw, Mapping) else (raw if isinstance(raw, list) else [])
        for entry in entries:
            if isinstance(entry, Mapping) and str(entry.get("memory") or "").strip():
                return MemoryItem(
                    id=str(entry.get("id") or ""),
                    memory=str(entry.get("memory")).strip(),
                    recorded_date=date_iso,
                )
        return None

    def add_user_memories(
        self,
        *,
        employee_id: str,
        user_message: str,
        current_date_iso: str | None = None,
        conversation_id: str | None = None,
        infer: bool = True,
        skip_prefilter: bool = False,
    ) -> list[str]:
        """Extract and persist durable personal facts from an employee's message only."""
        eid = _require_employee_id(employee_id)
        cleaned = " ".join((user_message or "").split()).strip()
        if not cleaned or contains_sensitive_secret(cleaned):
            return []
        if not skip_prefilter and not should_consider_for_memory(cleaned):
            return []

        date_iso = resolve_current_date_iso(current_date_iso)
        # Avoid conflicting duplicate profile facts without asking Mem0's LLM to infer updates.
        # get_all + update remain tenant-scoped and use only the configured embedding provider.
        if not infer:
            category = _profile_fact_category(cleaned)
            if category:
                try:
                    for existing in self.list_permanent_memories(employee_id=eid, limit=100):
                        if _profile_fact_category(existing.memory) == category and existing.id:
                            self._memory.update(existing.id, text=cleaned)
                            return [cleaned]
                except Exception as exc:
                    logger.warning("Could not reconcile an existing profile memory: %s", type(exc).__name__)

        message_payload = cleaned if not infer else f"[Message date: {date_iso}] {cleaned}"
        metadata: dict[str, Any] = {
            "source": "employee_chat",
            "recorded_date": date_iso,
        }
        if conversation_id and str(conversation_id).strip():
            metadata["conversation_id"] = str(conversation_id).strip()

        raw = self._memory.add(
            [{"role": "user", "content": message_payload}],
            user_id=eid,
            metadata=metadata,
            infer=infer,
        )
        results: list[Any]
        if isinstance(raw, Mapping):
            results = list(raw.get("results") or [])
        elif isinstance(raw, list):
            results = raw
        else:
            results = []

        stored: list[str] = []
        for entry in results:
            if not isinstance(entry, Mapping):
                continue
            mem = " ".join(str(entry.get("memory") or "").split()).strip()
            if mem:
                stored.append(mem)
        return stored

    def close(self) -> None:
        """Close underlying PGVector connection pool cleanly during app shutdown."""
        vector_store = getattr(self._memory, "vector_store", None)
        pool = getattr(vector_store, "connection_pool", None)
        if pool is not None and hasattr(pool, "close"):
            try:
                pool.close()
            except Exception as exc:
                logger.warning("Failed to close Mem0 connection pool cleanly: %s", type(exc).__name__)


def create_memory_service(settings: BackendSettings) -> Mem0EmployeeMemoryService | None:
    """Create the Mem0 employee memory service when enabled and backed by PostgreSQL."""
    if not settings.memory_enabled:
        return None
    if not (settings.database_url or "").strip().lower().startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
        logger.info("Employee memory disabled: non-PostgreSQL DATABASE_URL configured.")
        return None
    if not (settings.gemini_api_key or "").strip():
        logger.info("Employee memory disabled: GEMINI_API_KEY is not configured.")
        return None
    return Mem0EmployeeMemoryService.from_settings(settings)

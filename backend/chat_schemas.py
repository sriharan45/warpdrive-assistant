"""Pydantic v2 request and response schemas for Employee Chat & Admin Review APIs (Phase 23)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


FeedbackRatingLiteral = Literal["helpful", "unhelpful"]


class ChatAskRequest(BaseModel):
    """Employee chat request; strictly forbids provider/system overrides."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=16_000)
    conversation_id: uuid.UUID | None = None

    @field_validator("question")
    @classmethod
    def _clean_question(cls, val: str) -> str:
        stripped = val.strip()
        if not stripped:
            raise ValueError("Question must not be empty or whitespace-only.")
        return stripped


class ConversationUpdateRequest(BaseModel):
    """Employee request to rename a conversation title."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, val: str) -> str:
        stripped = val.strip()
        if not stripped:
            raise ValueError("Conversation title must not be empty.")
        return stripped[:200]


class FeedbackSubmitRequest(BaseModel):
    """Employee answer quality feedback submission."""

    model_config = ConfigDict(extra="forbid")

    rating: FeedbackRatingLiteral
    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, val: str | None) -> str | None:
        if val is None:
            return None
        stripped = val.strip()
        return stripped[:1000] if stripped else None


class CitationOut(BaseModel):
    """Structured citation returned separately from generated answer prose."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    chunk_id: str
    original_filename: str
    page_number: int | None = None
    supporting_excerpt: str
    source_relevance_score: float


class FeedbackOut(BaseModel):
    """Persisted employee feedback summary."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    message_id: uuid.UUID
    employee_id: uuid.UUID
    rating: FeedbackRatingLiteral
    reason: str | None = None
    created_at: datetime
    updated_at: datetime


class ChatAskResponse(BaseModel):
    """Grounded chat turn output with citations and provider metadata."""

    model_config = ConfigDict(extra="forbid")

    conversation_id: uuid.UUID
    conversation_title: str
    user_message_id: uuid.UUID
    assistant_message_id: uuid.UUID
    answer: str
    grounded: bool
    citations: list[CitationOut]
    provider: str
    model_name: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    context_truncated: bool
    created_at: datetime


class ConversationSummary(BaseModel):
    """Paginated conversation summary item for Employee history."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    message_count: int
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ConversationSummary]
    total: int


class ChatMessageOut(BaseModel):
    """Single message inside conversation history."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    provider: str | None = None
    model_name: str | None = None
    latency_ms: int | None = None
    token_usage: dict[str, Any] | None = None
    citations: list[CitationOut] = Field(default_factory=list)
    feedback: FeedbackOut | None = None
    created_at: datetime


class ConversationDetailResponse(BaseModel):
    """Complete active employee conversation with chronological messages."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[ChatMessageOut]


class ConversationDeleteResponse(BaseModel):
    """Transparent soft-deletion confirmation preserving administrative audit notice."""

    model_config = ConfigDict(extra="forbid")

    deleted: bool
    id: uuid.UUID
    deleted_at: datetime
    retained_for_admin_audit: bool
    detail: str


class MessageCitationsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: uuid.UUID
    citations: list[CitationOut]


class AdminTenantAuditFailure(BaseModel):
    """Sanitized descriptor when a tenant DB could not be queried during admin audit."""

    model_config = ConfigDict(extra="forbid")

    employee_id: uuid.UUID
    employee_email: str
    error_type: str


class AdminConversationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    employee_id: uuid.UUID
    employee_email: str
    employee_name: str
    title: str
    message_count: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None


class AdminConversationListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AdminConversationSummary]
    total: int
    partial: bool = False
    tenant_total: int = 0
    tenants_scanned: int = 0
    has_more_tenants: bool = False
    failed_employee_count: int = 0
    failed_employees: list[AdminTenantAuditFailure] = Field(default_factory=list)


class AdminConversationDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    employee_id: uuid.UUID
    employee_email: str
    employee_name: str
    title: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    messages: list[ChatMessageOut]


class AdminFeedbackItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    message_id: uuid.UUID
    conversation_id: uuid.UUID
    employee_id: uuid.UUID
    employee_email: str
    rating: FeedbackRatingLiteral
    reason: str | None = None
    assistant_excerpt: str
    provider: str | None = None
    model_name: str | None = None
    created_at: datetime


class AdminFeedbackListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AdminFeedbackItem]
    total: int
    partial: bool = False
    tenant_total: int = 0
    tenants_scanned: int = 0
    has_more_tenants: bool = False
    failed_employee_count: int = 0
    failed_employees: list[AdminTenantAuditFailure] = Field(default_factory=list)


class AdminUsageEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    employee_id: uuid.UUID
    employee_email: str
    conversation_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None
    provider: str
    model_name: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int
    status: str
    created_at: datetime


class AdminUsageSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_requests: int
    success_count: int
    no_evidence_count: int
    error_count: int
    rate_limited_count: int
    timeout_count: int
    total_input_tokens: int
    total_output_tokens: int
    avg_latency_ms: float | None = None


class AdminUsageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: AdminUsageSummary
    items: list[AdminUsageEventOut]
    total: int

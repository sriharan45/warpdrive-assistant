"""Pydantic v2 request and response schemas for Admin Document Management APIs (Phase 22)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict


DocumentStatusLiteral = Literal["uploaded", "processing", "indexed", "failed", "deleted"]


class DocumentSummary(BaseModel):
    """Sanitized document record representation (never exposes local paths)."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    original_filename: str
    file_type: Literal["pdf", "docx", "txt"]
    file_size: int
    checksum: str
    status: DocumentStatusLiteral
    chunk_count: int
    uploaded_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    indexed_at: datetime | None = None
    error_message: str | None = None


class DocumentListResponse(BaseModel):
    """Paginated Admin document listing."""

    model_config = ConfigDict(extra="forbid")

    items: list[DocumentSummary]
    total: int


class DocumentStatusResponse(BaseModel):
    """Focused processing-status payload for polling/status checks."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    status: DocumentStatusLiteral
    chunk_count: int
    indexed_at: datetime | None = None
    updated_at: datetime
    error_message: str | None = None


class DocumentDeleteResponse(BaseModel):
    """Confirmation of document deletion and chunk cleanup."""

    model_config = ConfigDict(extra="forbid")

    deleted: bool
    id: uuid.UUID
    chunks_removed: int

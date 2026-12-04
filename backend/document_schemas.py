"""Pydantic v2 request and response schemas for Admin Document Management APIs (Phase 22)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field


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


class DocxInlineRun(BaseModel):
    """Formatted inline span inside an original DOCX paragraph or list item."""

    model_config = ConfigDict(extra="forbid")

    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False


class DocxPreviewBlock(BaseModel):
    """Structured reading-order block preserving DOCX headings, lists, formatting, and tables."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["heading", "paragraph", "list_item", "table"]
    level: int | None = None
    ordered: bool | None = None
    runs: list[DocxInlineRun] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)


class DocumentOriginalPreviewResponse(BaseModel):
    """Structured original-file preview metadata/content for Admin Document viewer."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    original_filename: str
    file_type: Literal["pdf", "docx", "txt"]
    file_size: int
    content_type: str
    page_count: int | None = None
    raw_text: str | None = None
    docx_blocks: list[DocxPreviewBlock] | None = None


class DocumentExtractedChunkOut(BaseModel):
    """Single indexed text chunk returned for Admin extracted-text inspection."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    chunk_index: int
    page_number: int | None = None
    section_heading: str | None = None
    token_count: int
    content: str


class DocumentExtractedTextResponse(BaseModel):
    """Indexed extracted chunks associated with a managed document."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    original_filename: str
    file_type: Literal["pdf", "docx", "txt"]
    status: DocumentStatusLiteral
    total_chunks: int
    chunks: list[DocumentExtractedChunkOut]

"""Pydantic request and response schemas for employee memory inspection and CRUD (Phase 34)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MemoryRecordOut(BaseModel):
    """Unified employee-scoped view of a permanent or temporary memory record."""

    model_config = ConfigDict(extra="forbid")

    id: str
    category: Literal["permanent", "temporary"]
    content: str
    memory_type: str
    status: str
    recorded_date: str | None = None
    event_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: str | datetime | None = None
    updated_at: str | datetime | None = None


class MemoryListResponse(BaseModel):
    """Employee's own listed permanent and temporary memories."""

    model_config = ConfigDict(extra="forbid")

    memories: list[MemoryRecordOut]
    total: int


class MemoryCreateRequest(BaseModel):
    """Explicit save request for creating a permanent or temporary memory."""

    model_config = ConfigDict(extra="forbid")

    category: Literal["permanent", "temporary"] = "permanent"
    content: str = Field(min_length=1, max_length=2000)
    memory_type: Literal["task", "plan", "work_progress", "event"] = "task"
    duration_days: int | None = Field(default=None, ge=1, le=365)
    event_at: datetime | None = None


class MemoryUpdateRequest(BaseModel):
    """Update content, status, event date, or expiry duration of an employee's memory."""

    model_config = ConfigDict(extra="forbid")

    content: str | None = Field(default=None, min_length=1, max_length=2000)
    status: Literal["active", "completed", "cancelled"] | None = None
    duration_days: int | None = Field(default=None, ge=1, le=365)
    event_at: datetime | None = None


class MemoryDeleteResponse(BaseModel):
    """Confirmation of deleted employee memory."""

    model_config = ConfigDict(extra="forbid")

    deleted: bool
    id: str
    category: Literal["permanent", "temporary"]

"""Strict Pydantic v2 request/response schemas for TinyLM FastAPI backend (Phase 18)."""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, StrictStr, field_validator


def _reject_bool_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("Expected an integer value (booleans and floats are not allowed).")
    return int(value)


def _reject_bool_float(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Expected a numeric value (booleans are not allowed).")
    val = float(value)
    if not math.isfinite(val):
        raise ValueError("Numeric value must be finite.")
    return val


StrictNonBoolInt = Annotated[int, BeforeValidator(_reject_bool_int)]
StrictFiniteFloat = Annotated[float, BeforeValidator(_reject_bool_float)]


class DefaultGenerationSchema(BaseModel):
    """Default generation settings schema exposed via model status."""

    model_config = ConfigDict(extra="forbid")

    max_new_tokens: StrictNonBoolInt
    temperature: StrictFiniteFloat
    top_k: StrictNonBoolInt | None
    top_p: StrictFiniteFloat | None
    greedy: StrictBool
    seed: StrictNonBoolInt | None


class HealthResponse(BaseModel):
    """Health and model-readiness payload for GET /health."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "degraded"]
    model_loaded: StrictBool
    ready: StrictBool
    detail: str | None = None


class ModelStatusResponse(BaseModel):
    """Sanitized runtime metadata for GET /api/model/status (no filesystem paths)."""

    model_config = ConfigDict(extra="forbid")

    loaded: StrictBool
    model_name: str
    tokenizer_type: str
    vocab_size: StrictNonBoolInt
    context_length: StrictNonBoolInt
    parameter_count: StrictNonBoolInt
    checkpoint_step: StrictNonBoolInt | None
    device: str
    max_allowed_tokens: StrictNonBoolInt
    default_generation: DefaultGenerationSchema


class GenerateRequest(BaseModel):
    """Validated generation payload for POST /api/generate."""

    model_config = ConfigDict(extra="forbid")

    prompt: StrictStr = Field(..., min_length=1, max_length=4000)
    max_new_tokens: StrictNonBoolInt = Field(default=120, ge=1, le=512)
    temperature: StrictFiniteFloat = Field(default=0.8, gt=0.0, le=2.0)
    top_k: StrictNonBoolInt | None = Field(default=40, ge=1, le=512)
    top_p: StrictFiniteFloat | None = Field(default=0.9, gt=0.0, le=1.0)
    greedy: StrictBool = False
    seed: StrictNonBoolInt | None = Field(default=42, ge=0, le=2_147_483_647)

    @field_validator("prompt")
    @classmethod
    def _validate_non_whitespace_prompt(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("Prompt must not be empty or whitespace-only.")
        return value


class GenerateResponse(BaseModel):
    """Generation response and telemetry for POST /api/generate."""

    model_config = ConfigDict(extra="forbid")

    generated_text: str
    prompt: str
    generated_token_count: int
    tokenizer_type: str
    elapsed_sec: float
    tokens_per_sec: float
    stopped_on_eos: bool
    context_truncated: bool
    checkpoint_step: int | None
    prompt_token_count: int
    unk_token_count: int


class ErrorResponse(BaseModel):
    """Sanitized API error structure."""

    model_config = ConfigDict(extra="forbid")

    detail: str
    error_code: str

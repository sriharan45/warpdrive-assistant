"""HTTP endpoints for TinyLM FastAPI backend (Phase 18)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from backend.config import BackendSettings
from backend.database import check_db_health
from backend.lifespan import RequestCapacityGuard
from backend.schemas import (
    DefaultGenerationSchema,
    GenerateRequest,
    GenerateResponse,
    HealthResponse,
    ModelStatusResponse,
)


router = APIRouter()


def _get_engine_or_503(request: Request) -> Any:
    if getattr(request.app.state, "tinylm_disabled", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Legacy TinyLM generation endpoint is disabled in Gemini mode.",
        )
    load_error = getattr(request.app.state, "load_error", None)
    engine = getattr(request.app.state, "engine", None)
    if load_error is not None or engine is None or not getattr(engine, "is_loaded", False):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Inference model is not loaded.",
        )
    return engine


@router.get("/health/live")
async def liveness_check() -> JSONResponse:
    """Return process liveness without touching Neon or external LLM services."""
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"status": "alive"},
    )


@router.get("/health/ready", response_model=HealthResponse)
@router.get("/health", response_model=HealthResponse)
async def health_check(request: Request) -> JSONResponse:
    """Return 200 when active LLM/checkpoint runtime (and DB if configured) are ready; else 503."""
    tinylm_disabled = bool(getattr(request.app.state, "tinylm_disabled", False))
    load_error = getattr(request.app.state, "load_error", None)
    engine = getattr(request.app.state, "engine", None)
    model_ready = load_error is None and engine is not None and bool(getattr(engine, "is_loaded", False))
    llm_provider = getattr(request.app.state, "llm_provider", None)
    llm_ready = llm_provider is not None and bool(getattr(llm_provider, "is_ready", lambda: False)())

    compute_ready = llm_ready if tinylm_disabled else model_ready

    db_error = getattr(request.app.state, "db_error", None)
    db_engine = getattr(request.app.state, "db_engine", None)
    db_ready = True
    if db_error is not None:
        db_ready = False
    elif db_engine is not None:
        db_ready = check_db_health(db_engine)

    if compute_ready and db_ready:
        payload = HealthResponse(status="ok", model_loaded=model_ready, ready=True)
        return JSONResponse(status_code=status.HTTP_200_OK, content=payload.model_dump())

    if compute_ready and not db_ready:
        detail = "Database connectivity check failed."
    elif tinylm_disabled:
        detail = "Configured LLM provider is unavailable."
    else:
        detail = "Model checkpoint failed to load or engine is unavailable."
    payload = HealthResponse(
        status="degraded",
        model_loaded=model_ready,
        ready=False,
        detail=detail,
    )
    return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=payload.model_dump())



@router.get("/api/model/status", response_model=ModelStatusResponse)
async def model_status(request: Request) -> ModelStatusResponse:
    """Return sanitized metadata for the TinyLM runtime."""
    settings: BackendSettings = request.app.state.settings
    defaults = settings.default_generation

    if getattr(request.app.state, "tinylm_disabled", False):
        return ModelStatusResponse(
            loaded=False,
            model_name="TinyLM (disabled)",
            tokenizer_type="disabled",
            vocab_size=0,
            context_length=0,
            parameter_count=0,
            checkpoint_step=None,
            device=settings.device,
            max_allowed_tokens=settings.max_allowed_tokens,
            default_generation=DefaultGenerationSchema(
                max_new_tokens=defaults.max_new_tokens,
                temperature=defaults.temperature,
                top_k=defaults.top_k,
                top_p=defaults.top_p,
                greedy=defaults.greedy,
                seed=defaults.seed,
            ),
        )

    engine = _get_engine_or_503(request)
    raw_status = engine.status()

    return ModelStatusResponse(
        loaded=True,
        model_name="TinyLM-BPE-512" if raw_status.get("tokenizer_type") == "bpe" else "TinyLM",
        tokenizer_type=str(raw_status.get("tokenizer_type") or "unknown"),
        vocab_size=int(raw_status["vocab_size"]),
        context_length=int(raw_status["context_length"]),
        parameter_count=int(raw_status["parameter_count"]),
        checkpoint_step=raw_status.get("checkpoint_step"),
        device=str(raw_status.get("device") or "cpu"),
        max_allowed_tokens=int(raw_status.get("max_allowed_tokens") or settings.max_allowed_tokens),
        default_generation=DefaultGenerationSchema(
            max_new_tokens=defaults.max_new_tokens,
            temperature=defaults.temperature,
            top_k=defaults.top_k,
            top_p=defaults.top_p,
            greedy=defaults.greedy,
            seed=defaults.seed,
        ),
    )

@router.post("/api/generate", response_model=GenerateResponse)
async def generate_text(request: Request, body: GenerateRequest) -> GenerateResponse:
    """Validate prompt/settings, enforce bounded capacity, and run CPU generation in threadpool."""
    settings: BackendSettings = request.app.state.settings

    if len(body.prompt) > settings.max_prompt_chars:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Prompt exceeds maximum allowed length of {settings.max_prompt_chars} characters.",
        )

    defaults = settings.default_generation
    max_new_tokens = (
        body.max_new_tokens if "max_new_tokens" in body.model_fields_set else defaults.max_new_tokens
    )
    temperature = body.temperature if "temperature" in body.model_fields_set else defaults.temperature
    top_k = body.top_k if "top_k" in body.model_fields_set else defaults.top_k
    top_p = body.top_p if "top_p" in body.model_fields_set else defaults.top_p
    greedy = body.greedy if "greedy" in body.model_fields_set else defaults.greedy
    seed = body.seed if "seed" in body.model_fields_set else defaults.seed

    if max_new_tokens > settings.max_allowed_tokens:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"'max_new_tokens' ({max_new_tokens}) exceeds maximum allowed limit ({settings.max_allowed_tokens}).",
        )

    engine = _get_engine_or_503(request)
    guard: RequestCapacityGuard = request.app.state.capacity_guard

    if not guard.try_acquire():
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Server inference capacity reached. Please retry shortly.",
        )

    try:
        from generation.engine import GenerationConfig

        gen_config = GenerationConfig(
            max_new_tokens=max_new_tokens,
            temperature=temperature,
            top_k=top_k,
            top_p=top_p,
            greedy=greedy,
            seed=seed,
            device="cpu",
        )
        try:
            result = await run_in_threadpool(engine.generate, body.prompt, gen_config)
        except (ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid generation request: {exc}",
            ) from exc
        except RuntimeError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Inference engine is temporarily unavailable.",
            ) from exc
    finally:
        guard.release()

    return GenerateResponse(
        generated_text=result.generated_text,
        prompt=result.prompt,
        generated_token_count=result.num_generated_tokens,
        tokenizer_type=result.tokenizer_type,
        elapsed_sec=result.elapsed_sec,
        tokens_per_sec=result.tokens_per_sec,
        stopped_on_eos=result.stopped_on_eos,
        context_truncated=result.context_truncated,
        checkpoint_step=result.checkpoint_step,
        prompt_token_count=result.prompt_token_count,
        unk_token_count=result.unk_token_count,
    )

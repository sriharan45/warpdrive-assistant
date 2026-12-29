"""FastAPI lifespan management and bounded concurrency guard for TinyLM (Phase 18)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
import logging
import threading
from typing import Any

from fastapi import FastAPI

from backend.config import BackendSettings, load_backend_settings
from backend.database import check_db_health, create_db_engine, create_session_factory
from backend.email_service import DevelopmentInvitationDelivery
from backend.invitation_delivery_service import InvitationDeliveryDispatcher
from backend.embeddings import create_embedding_provider
from backend.llm_provider import create_llm_provider
from backend.memory_classifier import MemoryClassifier
from backend.neon_client import NeonManagementClient
from backend.rate_limit import DistributedLoginRateLimiter, DistributedSlidingWindowLimiter
from backend.storage import CloudflareR2Storage, LocalDocumentStorage, NeonDocumentStorage
from backend.temporary_memory_service import TemporaryMemoryService
from backend.tenant_provisioning_service import TenantProvisioningDispatcher, TenantProvisioningService
from backend.tenant_router import TenantClientManager


logger = logging.getLogger("tinylm.backend")


class RequestCapacityGuard:
    """Bounded active-plus-queued request gate preventing unbounded CPU queue buildup."""

    def __init__(self, max_in_flight: int) -> None:
        if not isinstance(max_in_flight, int) or isinstance(max_in_flight, bool) or max_in_flight < 1:
            raise ValueError(f"'max_in_flight' must be >= 1, got {max_in_flight!r}.")
        self.max_in_flight = max_in_flight
        self._lock = threading.Lock()
        self._in_flight = 0

    @property
    def in_flight(self) -> int:
        with self._lock:
            return self._in_flight

    def try_acquire(self) -> bool:
        with self._lock:
            if self._in_flight >= self.max_in_flight:
                return False
            self._in_flight += 1
            return True

    def release(self) -> None:
        with self._lock:
            if self._in_flight > 0:
                self._in_flight -= 1


def default_engine_factory(settings: BackendSettings) -> Any:
    """Lazily import and create CPU TinyLMInference engine only when legacy mode is active."""
    from generation.engine import TinyLMInference

    return TinyLMInference(
        checkpoint_path=settings.checkpoint_path,
        vocab_path=settings.vocab_path,
        merges_path=settings.merges_path,
        tokenizer_type=settings.tokenizer_type,
        device=settings.device,
        max_allowed_tokens=settings.max_allowed_tokens,
    )


def create_lifespan(
    settings: BackendSettings | None = None,
    engine_factory: Callable[[BackendSettings], Any] | None = None,
):
    """Build FastAPI lifespan context manager loading/unloading TinyLMInference once."""
    resolved_settings = settings or load_backend_settings()
    factory = engine_factory or default_engine_factory

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = resolved_settings
        app.state.capacity_guard = RequestCapacityGuard(resolved_settings.max_concurrent_requests)
        app.state.engine = None
        app.state.tinylm_disabled = False
        app.state.load_error = None
        app.state.db_engine = None
        app.state.db_session_factory = None
        app.state.db_error = None
        app.state.login_rate_limiter = DistributedLoginRateLimiter(
            max_attempts=resolved_settings.login_max_attempts,
            window_seconds=resolved_settings.login_window_seconds,
            session_factory_provider=lambda: getattr(app.state, "db_session_factory", None),
        )
        app.state.chat_rate_limiter = DistributedSlidingWindowLimiter(
            max_requests=resolved_settings.chat_rate_limit_max_requests,
            window_seconds=resolved_settings.chat_rate_limit_window_seconds,
            session_factory_provider=lambda: getattr(app.state, "db_session_factory", None),
        )
        app.state.employee_check_rate_limiter = DistributedSlidingWindowLimiter(
            max_requests=30,
            window_seconds=60,
            session_factory_provider=lambda: getattr(app.state, "db_session_factory", None),
        )
        app.state.memory_rate_limiter = DistributedSlidingWindowLimiter(
            max_requests=60,
            window_seconds=60,
            session_factory_provider=lambda: getattr(app.state, "db_session_factory", None),
        )
        app.state.invitation_delivery = DevelopmentInvitationDelivery(
            expose_url=resolved_settings.expose_dev_invite_url
        )
        app.state.invitation_delivery_dispatcher = None
        app.state.document_storage = None
        app.state.storage_error = None
        app.state.embedding_provider = None
        app.state.embedding_error = None
        app.state.llm_provider = None
        app.state.llm_error = None
        app.state.memory_service = None
        app.state.memory_error = None
        app.state.temporary_memory_service = None
        app.state.memory_classifier = None
        app.state.tenant_client_manager = None
        app.state.tenant_provisioning_service = None
        app.state.tenant_provisioning_dispatcher = None

        if resolved_settings.database_url:
            try:
                db_engine = create_db_engine(resolved_settings.database_url)
                if not check_db_health(db_engine):
                    raise RuntimeError("Database connectivity check failed.")
                app.state.db_engine = db_engine
                app.state.db_session_factory = create_session_factory(db_engine)
            except Exception as exc:
                logger.exception("Failed to initialize database during startup: %s", type(exc).__name__)
                app.state.db_error = "Database connection failed."
                if resolved_settings.fail_fast_on_startup:
                    raise

        try:
            if resolved_settings.document_storage_provider == "cloudflare_r2":
                app.state.document_storage = CloudflareR2Storage(
                    endpoint_url=resolved_settings.r2_endpoint_url,
                    bucket_name=resolved_settings.r2_bucket_name,
                    access_key_id=resolved_settings.r2_access_key_id,
                    secret_access_key=resolved_settings.r2_secret_access_key,
                )
            elif resolved_settings.document_storage_provider == "neon_db":
                app.state.document_storage = NeonDocumentStorage(
                    session_factory=app.state.db_session_factory,
                    max_bytes=resolved_settings.max_upload_file_bytes,
                )
            elif resolved_settings.document_storage_provider == "local":
                app.state.document_storage = LocalDocumentStorage(
                    base_dir=resolved_settings.local_document_storage_dir
                )
            else:
                raise ValueError(
                    f"Unsupported document_storage_provider: {resolved_settings.document_storage_provider!r}"
                )
        except Exception as exc:
            logger.exception("Failed to initialize document storage: %s", type(exc).__name__)
            app.state.storage_error = "Document storage initialization failed."
            if resolved_settings.fail_fast_on_startup:
                raise

        try:
            app.state.embedding_provider = create_embedding_provider(
                provider_name=resolved_settings.embedding_provider,
                dimensions=resolved_settings.embedding_dimension,
                api_key=resolved_settings.gemini_api_key,
                model_name=resolved_settings.gemini_embedding_model,
            )
        except Exception as exc:
            logger.exception("Failed to initialize embedding provider: %s", type(exc).__name__)
            app.state.embedding_error = "Embedding provider initialization failed."

        if engine_factory is not None or resolved_settings.is_legacy_tinylm_enabled():
            engine = factory(resolved_settings)
            try:
                engine.load()
                app.state.engine = engine
                st = engine.status()
                logger.info(
                    "Loaded TinyLM inference engine: tokenizer=%s vocab=%s step=%s params=%s",
                    st.get("tokenizer_type"),
                    st.get("vocab_size"),
                    st.get("checkpoint_step"),
                    st.get("parameter_count"),
                )
            except Exception as exc:
                logger.exception("Failed to load TinyLM inference model during startup: %s", type(exc).__name__)
                try:
                    engine.unload()
                except Exception:
                    pass
                app.state.engine = None
                app.state.load_error = "Model checkpoint failed to load."
                if resolved_settings.fail_fast_on_startup:
                    raise
        else:
            app.state.tinylm_disabled = True
            logger.info(
                "Skipped TinyLM/PyTorch startup load (Gemini mode active; legacy /api/generate disabled)."
            )

        try:
            app.state.llm_provider = create_llm_provider(
                provider_name=resolved_settings.llm_provider,
                gemini_api_key=resolved_settings.gemini_api_key,
                gemini_model=resolved_settings.gemini_model,
                gemini_timeout_seconds=resolved_settings.gemini_timeout_seconds,
                tinylm_engine=app.state.engine,
            )
        except Exception as exc:
            logger.warning("LLM provider %r not active at startup: %s", resolved_settings.llm_provider, type(exc).__name__)
            app.state.llm_provider = None
            app.state.llm_error = "LLM provider is not configured."

        neon_client = None
        if resolved_settings.neon_api_key:
            try:
                neon_client = NeonManagementClient(
                    api_key=resolved_settings.neon_api_key,
                    base_url=resolved_settings.neon_api_base_url,
                    org_id=resolved_settings.neon_org_id,
                    region_id=resolved_settings.neon_region_id,
                    pg_version=resolved_settings.neon_pg_version,
                    timeout_seconds=resolved_settings.neon_timeout_seconds,
                    readiness_timeout_seconds=resolved_settings.neon_readiness_timeout_seconds,
                    readiness_poll_interval_seconds=resolved_settings.neon_readiness_poll_interval_seconds,
                )
            except Exception as exc:
                logger.warning("Neon provisioning client not active at startup: %s", type(exc).__name__)
                neon_client = None

        prov_service = TenantProvisioningService(
            neon_client=neon_client,
            encryption_key=resolved_settings.tenant_secret_encryption_key,
            lease_seconds=resolved_settings.tenant_provisioning_lease_seconds,
        )
        app.state.tenant_provisioning_service = prov_service
        app.state.tenant_client_manager = TenantClientManager(settings=resolved_settings)

        if app.state.db_session_factory is not None:
            invitation_dispatcher = InvitationDeliveryDispatcher(
                session_factory=app.state.db_session_factory,
                provider=app.state.invitation_delivery,
                encryption_key=resolved_settings.tenant_secret_encryption_key or resolved_settings.jwt_secret,
                frontend_base_url=resolved_settings.frontend_base_url,
            )
            invitation_dispatcher.start()
            app.state.invitation_delivery_dispatcher = invitation_dispatcher

        if (
            resolved_settings.tenant_provisioning_dispatcher_enabled
            and neon_client is not None
            and app.state.db_session_factory is not None
        ):
            dispatcher = TenantProvisioningDispatcher(
                session_factory=app.state.db_session_factory,
                provisioning_service=prov_service,
                poll_interval_seconds=resolved_settings.tenant_provisioning_dispatch_interval_seconds,
            )
            dispatcher.start()
            app.state.tenant_provisioning_dispatcher = dispatcher

        if resolved_settings.memory_enabled:
            app.state.temporary_memory_service = TemporaryMemoryService(
                default_retention_days=resolved_settings.temporary_memory_default_days,
                default_top_k=resolved_settings.temporary_memory_top_k,
                cleanup_on_read=resolved_settings.temporary_memory_cleanup_on_read,
            )
            app.state.memory_classifier = MemoryClassifier(
                gemini_api_key=(
                    resolved_settings.gemini_api_key if resolved_settings.memory_classifier_use_llm else None
                ),
                gemini_model=(resolved_settings.memory_model or resolved_settings.gemini_model),
                timeout_seconds=resolved_settings.gemini_timeout_seconds,
            )
            if resolved_settings.memory_classifier_use_llm and not resolved_settings.gemini_api_key:
                logger.warning(
                    "MEMORY_CLASSIFIER_USE_LLM is enabled but GEMINI_API_KEY is missing; deterministic fallback will be used."
                )
            logger.info(
                "Initialized local-only per-employee tenant memory router (max_cached_clients=%s).",
                resolved_settings.tenant_pool_max_cached_clients,
            )

        try:
            yield
        finally:
            active_invitation_dispatcher = getattr(app.state, "invitation_delivery_dispatcher", None)
            app.state.invitation_delivery_dispatcher = None
            if active_invitation_dispatcher is not None:
                try:
                    active_invitation_dispatcher.stop(timeout=2.0)
                except Exception as exc:
                    logger.warning("Error stopping invitation delivery dispatcher: %s", type(exc).__name__)

            active_dispatcher = getattr(app.state, "tenant_provisioning_dispatcher", None)
            app.state.tenant_provisioning_dispatcher = None
            if active_dispatcher is not None:
                try:
                    active_dispatcher.stop(timeout=2.0)
                except Exception as exc:
                    logger.warning("Error stopping tenant provisioning dispatcher: %s", type(exc).__name__)

            active_engine = getattr(app.state, "engine", None)
            app.state.engine = None
            if active_engine is not None:
                try:
                    active_engine.unload()
                    logger.info("Unloaded TinyLM inference engine during shutdown.")
                except Exception as exc:
                    logger.warning("Error unloading engine during shutdown: %s", type(exc).__name__)

            active_tenant_manager = getattr(app.state, "tenant_client_manager", None)
            app.state.tenant_client_manager = None
            app.state.tenant_provisioning_service = None
            app.state.memory_service = None
            app.state.temporary_memory_service = None
            app.state.memory_classifier = None
            if active_tenant_manager is not None and hasattr(active_tenant_manager, "close_all"):
                try:
                    active_tenant_manager.close_all()
                except Exception as exc:
                    logger.warning("Error closing tenant client manager during shutdown: %s", type(exc).__name__)

            active_db_engine = getattr(app.state, "db_engine", None)
            app.state.db_engine = None
            app.state.db_session_factory = None
            if active_db_engine is not None:
                try:
                    active_db_engine.dispose()
                except Exception as exc:
                    logger.warning("Error disposing database engine during shutdown: %s", type(exc).__name__)

    return lifespan

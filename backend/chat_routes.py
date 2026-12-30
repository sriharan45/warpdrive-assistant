"""Authenticated Employee Chat, Conversation, Citation & Feedback APIs routed per tenant DB (Phase 23/34)."""

from __future__ import annotations

import logging
import uuid
from contextlib import ExitStack, contextmanager
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from backend.auth_dependencies import get_current_user
from backend.auth_schemas import DataDeletionCountsOut
from backend.chat_schemas import (
    ChatAskRequest,
    ChatAskResponse,
    ChatMessageOut,
    CitationOut,
    ConversationDeleteResponse,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationSummary,
    ConversationUpdateRequest,
    FeedbackOut,
    FeedbackSubmitRequest,
    MessageCitationsResponse,
)
from backend.config import BackendSettings
from backend.database import get_db_session
from backend.deletion_service import TenantDataPurgeUnavailableError, purge_employee_self_service_data
from backend.embeddings import EmbeddingProvider
from backend.llm_provider import (
    ConversationTurn,
    LLMProviderAuthError,
    LLMProviderConfigError,
    LLMProviderError,
    LLMProviderRateLimitError,
    LLMProviderTimeoutError,
    LLMProviderUnavailableError,
    ModelProvider,
)
from backend.memory_budget import memory_api_budget_available, record_memory_api_usage
from backend.memory_service import resolve_current_date_iso, should_consider_for_memory
from backend.models import AuditLog, UsageEvent, User, utcnow
from backend.rag_answer import run_rag_answer_pipeline
from backend.security import SlidingWindowRateLimiter, sanitize_audit_metadata
from backend.tenant_models import (
    TenantConversation,
    TenantFeedback,
    TenantMessage,
    TenantMessageCitation,
)
from backend.tenant_router import (
    TenantAccessSuspendedError,
    TenantClientManager,
    TenantClients,
    TenantNotProvisionedError,
)


logger = logging.getLogger("tinylm.chat")

chat_router = APIRouter(prefix="/api/chat", tags=["chat"])


def to_citation_out(row: TenantMessageCitation) -> CitationOut:
    """Convert TenantMessageCitation ORM row into sanitized API response schema."""
    return CitationOut(
        id=row.id,
        document_id=row.document_id,
        document_title=row.document_title_snapshot,
        chunk_id=row.source_chunk_id,
        original_filename=row.original_filename_snapshot,
        page_number=row.page_number,
        supporting_excerpt=row.supporting_excerpt,
        source_relevance_score=round(float(row.relevance_score), 4),
    )


def to_feedback_out(row: TenantFeedback) -> FeedbackOut:
    """Convert TenantFeedback ORM row into API response schema."""
    return FeedbackOut(
        id=row.id,
        message_id=row.message_id,
        employee_id=row.employee_id,
        rating=row.rating,  # type: ignore[arg-type]
        reason=row.reason,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def build_chat_messages_out(
    messages: list[TenantMessage],
    *,
    owner_user_id: uuid.UUID | None = None,
) -> list[ChatMessageOut]:
    """Serialize ordered tenant messages along with nested citations and feedback."""
    out: list[ChatMessageOut] = []
    for msg in messages:
        fb_row: TenantFeedback | None = None
        if msg.feedback_items:
            if owner_user_id is not None:
                fb_row = next((f for f in msg.feedback_items if f.employee_id == owner_user_id), None)
            else:
                fb_row = msg.feedback_items[0]
        out.append(
            ChatMessageOut(
                id=msg.id,
                role=msg.role,  # type: ignore[arg-type]
                content=msg.content,
                provider=msg.provider,
                model_name=msg.model_name,
                latency_ms=msg.latency_ms,
                token_usage=msg.token_usage,
                citations=[to_citation_out(c) for c in msg.citations],
                feedback=to_feedback_out(fb_row) if fb_row is not None else None,
                created_at=msg.created_at,
            )
        )
    return out


def _get_embedder_or_503(request: Request) -> EmbeddingProvider:
    embedder = getattr(request.app.state, "embedding_provider", None)
    emb_err = getattr(request.app.state, "embedding_error", None)
    if embedder is None or emb_err is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Embedding service is unavailable.",
        )
    return embedder


def _get_llm_provider_or_none(request: Request) -> ModelProvider | None:
    provider = getattr(request.app.state, "llm_provider", None)
    err = getattr(request.app.state, "llm_error", None)
    if err is not None:
        return None
    return provider


@contextmanager
def _lease_chat_tenant(
    request: Request,
    control_session: Session,
    employee_id: uuid.UUID,
) -> Iterator[TenantClients]:
    """Acquire an active-use lease on the authenticated employee's dedicated tenant DB client."""
    manager: TenantClientManager | None = getattr(request.app.state, "tenant_client_manager", None)
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Employee tenant database router is unavailable.",
        )
    try:
        with manager.lease_for_employee(control_session, employee_id=employee_id) as tenant:
            yield tenant
    except HTTPException:
        raise
    except TenantAccessSuspendedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Employee tenant database access is suspended.",
        ) from exc
    except TenantNotProvisionedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Employee tenant database is not provisioned yet.",
        ) from exc
    except Exception as exc:
        logger.warning("Failed resolving employee tenant DB for chat: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Employee tenant database is currently unavailable.",
        ) from exc


def _record_usage_event_isolated(
    request: Request,
    *,
    employee_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    provider: str,
    model_name: str,
    latency_ms: int,
    status_label: str,
) -> None:
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        return
    try:
        with factory() as s:
            s.add(
                UsageEvent(
                    employee_id=employee_id,
                    conversation_id=conversation_id,
                    message_id=None,
                    provider=provider,
                    model_name=model_name,
                    input_tokens=None,
                    output_tokens=None,
                    latency_ms=max(0, int(latency_ms)),
                    status=status_label,
                )
            )
            s.commit()
    except Exception:
        logger.warning("Failed to record failed chat usage event cleanly.")


def _derive_conversation_title(question: str) -> str:
    compact = " ".join(question.split())
    if len(compact) <= 120:
        return compact
    return compact[:117].rstrip() + "..."


def _get_owned_active_conversation(
    tenant_session: Session,
    conversation_id: uuid.UUID,
    employee_id: uuid.UUID,
    *,
    with_messages: bool = False,
) -> TenantConversation:
    stmt = select(TenantConversation).where(
        TenantConversation.id == conversation_id,
        TenantConversation.employee_id == employee_id,
        TenantConversation.deleted_at.is_(None),
    )
    if with_messages:
        stmt = stmt.options(
            selectinload(TenantConversation.messages).selectinload(TenantMessage.citations),
            selectinload(TenantConversation.messages).selectinload(TenantMessage.feedback_items),
        )
    conv = tenant_session.scalar(stmt)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )
    return conv


@chat_router.post("/ask", response_model=ChatAskResponse)
def ask_question(
    request: Request,
    body: ChatAskRequest,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> ChatAskResponse:
    """Authenticate employee, retrieve shared RAG + tenant context, and persist history strictly in tenant DB."""
    settings: BackendSettings = request.app.state.settings

    limiter: SlidingWindowRateLimiter | None = getattr(request.app.state, "chat_rate_limiter", None)
    if limiter is not None:
        allowed, retry_after = limiter.allow_request(f"chat:{current_user.id}")
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many chat requests. Please wait before asking another question.",
                headers={"Retry-After": str(retry_after)},
            )

    if len(body.question) > settings.chat_max_question_chars:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Question exceeds maximum length of {settings.chat_max_question_chars} characters.",
        )

    embedder = _get_embedder_or_503(request)
    llm_provider = _get_llm_provider_or_none(request)
    # Fail closed with HTTP 403/503 if tenant DB is suspended, unprovisioned, or unreachable;
    # hold an active-use lease across the request so cache eviction cannot dispose in-flight pools.
    with _lease_chat_tenant(request, session, current_user.id) as tenant_clients:
        # Flush any schema_version upgrade recorded while opening tenant_clients before RAG runs.
        session.commit()

        configured_provider = settings.llm_provider
        configured_model = (
            settings.gemini_model if configured_provider == "gemini" else "tinylm-bpe-512"
        )
        temp_memory_service = (
            getattr(request.app.state, "temporary_memory_service", None) if settings.memory_enabled else None
        )
        memory_classifier = getattr(request.app.state, "memory_classifier", None) if settings.memory_enabled else None
        memory_service = (
            tenant_clients.memory_service
            if (settings.memory_enabled and tenant_clients is not None)
            else None
        )
        current_date_iso = resolve_current_date_iso()

        def _run_rag_with_error_mapping(
            active_tenant_session: Session | None,
            history_turns: list[ConversationTurn],
            existing_conv_id: uuid.UUID | None,
        ):
            try:
                return run_rag_answer_pipeline(
                    session=session,
                    question=body.question,
                    embedding_provider=embedder,
                    llm_provider=llm_provider,
                    history=history_turns,
                    top_k=settings.rag_top_k,
                    min_similarity=settings.rag_min_similarity,
                    semantic_min_similarity=settings.rag_semantic_min_similarity,
                    max_context_chars=settings.rag_max_context_chars,
                    max_output_tokens=settings.max_output_tokens,
                    memory_service=memory_service,
                    temporary_memory_service=(
                        temp_memory_service if (active_tenant_session is not None and settings.memory_enabled) else None
                    ),
                    tenant_session=active_tenant_session,
                    employee_id=str(current_user.id),
                    employee_display_name=current_user.full_name,
                    memory_top_k=settings.memory_top_k,
                    temporary_memory_top_k=settings.temporary_memory_top_k,
                    memory_min_score=settings.memory_min_score,
                    memory_api_daily_calls_per_employee_limit=settings.memory_api_daily_calls_per_employee_limit,
                    memory_api_daily_calls_global_limit=settings.memory_api_daily_calls_global_limit,
                    memory_context_allow_external_llm=settings.memory_context_allow_external_llm,
                    current_date_iso=current_date_iso,
                )
            except LLMProviderRateLimitError as exc:
                session.rollback()
                _record_usage_event_isolated(
                    request,
                    employee_id=current_user.id,
                    conversation_id=existing_conv_id,
                    provider=configured_provider,
                    model_name=configured_model,
                    latency_ms=0,
                    status_label="rate_limited",
                )
                headers = {"Retry-After": str(exc.retry_after_seconds)} if exc.retry_after_seconds else None
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Answer generation quota or rate limit exceeded. Please try again later.",
                    headers=headers,
                ) from exc
            except LLMProviderTimeoutError as exc:
                session.rollback()
                _record_usage_event_isolated(
                    request,
                    employee_id=current_user.id,
                    conversation_id=existing_conv_id,
                    provider=configured_provider,
                    model_name=configured_model,
                    latency_ms=int(settings.gemini_timeout_seconds * 1000),
                    status_label="timeout",
                )
                raise HTTPException(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    detail="Answer generation timed out. Please retry.",
                ) from exc
            except (LLMProviderConfigError, LLMProviderAuthError, LLMProviderUnavailableError, LLMProviderError) as exc:
                session.rollback()
                _record_usage_event_isolated(
                    request,
                    employee_id=current_user.id,
                    conversation_id=existing_conv_id,
                    provider=configured_provider,
                    model_name=configured_model,
                    latency_ms=0,
                    status_label="error",
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Configured answer generation provider is currently unavailable.",
                ) from exc

        with tenant_clients.session_factory() as tenant_session:
            existing_conv_id: uuid.UUID | None = None
            history_turns: list[ConversationTurn] = []
            if body.conversation_id is not None:
                conv = _get_owned_active_conversation(
                    tenant_session,
                    body.conversation_id,
                    current_user.id,
                    with_messages=True,
                )
                existing_conv_id = conv.id
                prior_msgs = conv.messages[-6:]
                history_turns = [
                    ConversationTurn(role=m.role, content=m.content)  # type: ignore[arg-type]
                    for m in prior_msgs
                    if m.role in {"user", "assistant"}
                ]
            else:
                conv = TenantConversation(
                    employee_id=current_user.id,
                    title=_derive_conversation_title(body.question),
                )
                tenant_session.add(conv)
                tenant_session.flush()

            rag_res = _run_rag_with_error_mapping(tenant_session, history_turns, existing_conv_id)

            now = utcnow()
            conv.updated_at = now

            user_msg = TenantMessage(
                conversation_id=conv.id,
                role="user",
                content=body.question,
            )
            tenant_session.add(user_msg)
            tenant_session.flush()

            token_usage_payload = {
                "input_tokens": rag_res.input_tokens,
                "output_tokens": rag_res.output_tokens,
                "finish_reason": rag_res.finish_reason,
                "context_truncated": rag_res.context_truncated,
                "has_evidence": rag_res.has_evidence,
            }
            assistant_msg = TenantMessage(
                conversation_id=conv.id,
                role="assistant",
                content=rag_res.answer_text,
                provider=rag_res.provider_name,
                model_name=rag_res.model_name,
                latency_ms=rag_res.latency_ms,
                token_usage=token_usage_payload,
            )
            tenant_session.add(assistant_msg)
            tenant_session.flush()

            persisted_citations: list[TenantMessageCitation] = []
            for idx, cit in enumerate(rag_res.citations):
                row = TenantMessageCitation(
                    message_id=assistant_msg.id,
                    document_id=uuid.UUID(cit.document_id),
                    chunk_id=uuid.UUID(cit.chunk_id),
                    source_chunk_id=cit.chunk_id,
                    document_title_snapshot=cit.title,
                    original_filename_snapshot=cit.original_filename,
                    page_number=cit.page_number,
                    supporting_excerpt=cit.snippet,
                    relevance_score=float(cit.similarity_score),
                    citation_rank=idx,
                )
                tenant_session.add(row)
                persisted_citations.append(row)

            tenant_session.commit()

            conv_id = conv.id
            conv_title = conv.title
            user_msg_id = user_msg.id
            assistant_msg_id = assistant_msg.id
            assistant_content = assistant_msg.content
            assistant_created_at = assistant_msg.created_at
            citation_outs = [to_citation_out(c) for c in persisted_citations]

        # Control-plane stores aggregate usage counters only (no chat text or cross-DB FKs).
        session.add(
            UsageEvent(
                employee_id=current_user.id,
                conversation_id=conv_id,
                message_id=assistant_msg_id,
                provider=rag_res.provider_name,
                model_name=rag_res.model_name,
                input_tokens=rag_res.input_tokens,
                output_tokens=rag_res.output_tokens,
                latency_ms=rag_res.latency_ms,
                status=rag_res.usage_status,
            )
        )
        session.commit()

        if (
            settings.memory_enabled
            and (memory_service is not None or temp_memory_service is not None)
            and rag_res.finish_reason != "security_refusal"
        ):
            try:
                with tenant_clients.session_factory() as tenant_write_session:
                    if memory_classifier is not None and temp_memory_service is not None:
                        active_temp = temp_memory_service.list_memories(
                            tenant_write_session,
                            employee_id=current_user.id,
                            limit=10,
                        )
                        # list_memories may physically delete expired rows. Commit that bounded
                        # cleanup before LocalTenantEmployeeMemoryService opens its own session
                        # for a permanent-memory write. Keeping two SQLite write transactions
                        # open at once caused a database-is-locked failure in the acceptance
                        # harness; committing here also shortens the write transaction on Postgres.
                        tenant_write_session.commit()
                        # When enabled, classify every ordinary employee turn with Gemini.
                        # The classifier sends only the current message and bounded active-task
                        # summaries; credentials, injection attempts and oversized text are blocked
                        # inside MemoryClassifier before any network request.
                        classifier_can_call_llm = (
                            settings.memory_classifier_use_llm
                            and memory_api_budget_available(
                                session,
                                employee_id=current_user.id,
                                per_employee_limit=settings.memory_api_daily_calls_per_employee_limit,
                                global_daily_limit=settings.memory_api_daily_calls_global_limit,
                            )
                        )
                        cls_res = memory_classifier.classify(
                            body.question,
                            current_date_iso=current_date_iso,
                            active_temporary_memories=active_temp,
                            use_llm=classifier_can_call_llm,
                        )
                        if cls_res.llm_attempted:
                            record_memory_api_usage(
                                session,
                                employee_id=current_user.id,
                                operation="classifier",
                                status="success" if cls_res.used_llm else "error",
                            )
                        if cls_res.classification == "PERMANENT" and memory_service is not None:
                            for fact in cls_res.permanent_facts:
                                if not memory_api_budget_available(
                                    session,
                                    employee_id=current_user.id,
                                    per_employee_limit=settings.memory_api_daily_calls_per_employee_limit,
                                    global_daily_limit=settings.memory_api_daily_calls_global_limit,
                                ):
                                    break
                                try:
                                    memory_service.add_user_memories(
                                        employee_id=str(current_user.id),
                                        user_message=fact,
                                        current_date_iso=current_date_iso,
                                        conversation_id=str(conv_id),
                                        infer=False,
                                        skip_prefilter=True,
                                    )
                                    record_memory_api_usage(
                                        session,
                                        employee_id=current_user.id,
                                        operation="write",
                                        status="success",
                                    )
                                except Exception:
                                    record_memory_api_usage(
                                        session,
                                        employee_id=current_user.id,
                                        operation="write",
                                        status="error",
                                    )
                                    raise
                        elif cls_res.classification == "TEMPORARY":
                            for item in cls_res.temporary_items:
                                if item.action in {"complete", "cancel"}:
                                    target_status = "completed" if item.action == "complete" else "cancelled"
                                    updated = temp_memory_service.apply_task_status_update(
                                        tenant_write_session,
                                        employee_id=current_user.id,
                                        query_text=item.content,
                                        target_status=target_status,
                                        updated_content=item.content,
                                    )
                                    if not updated and item.action == "complete" and item.memory_type == "work_progress":
                                        temp_memory_service.create_memory(
                                            tenant_write_session,
                                            employee_id=current_user.id,
                                            memory_content=item.content,
                                            memory_type="work_progress",
                                            source_conversation_id=conv_id,
                                            event_at=item.event_at,
                                            duration_days=item.duration_days,
                                            status="active",
                                        )
                                else:
                                    temp_memory_service.create_memory(
                                        tenant_write_session,
                                        employee_id=current_user.id,
                                        memory_content=item.content,
                                        memory_type=item.memory_type,
                                        source_conversation_id=conv_id,
                                        event_at=item.event_at,
                                        duration_days=item.duration_days,
                                        status="active",
                                    )
                    elif memory_service is not None and should_consider_for_memory(body.question):
                        if memory_api_budget_available(
                            session,
                            employee_id=current_user.id,
                            per_employee_limit=settings.memory_api_daily_calls_per_employee_limit,
                            global_daily_limit=settings.memory_api_daily_calls_global_limit,
                        ):
                            try:
                                memory_service.add_user_memories(
                                    employee_id=str(current_user.id),
                                    user_message=body.question,
                                    current_date_iso=current_date_iso,
                                    conversation_id=str(conv_id),
                                    infer=False,
                                )
                                record_memory_api_usage(
                                    session,
                                    employee_id=current_user.id,
                                    operation="write",
                                    status="success",
                                )
                            except Exception:
                                record_memory_api_usage(
                                    session,
                                    employee_id=current_user.id,
                                    operation="write",
                                    status="error",
                                )
                                raise
                    tenant_write_session.commit()
                    session.commit()
            except Exception as exc:
                logger.warning("Failed to store employee conversational memory: %s", type(exc).__name__)
                try:
                    # Keep content-free counters for attempted classifier/Mem0 calls even if tenant writes fail.
                    session.commit()
                except Exception:
                    session.rollback()

        return ChatAskResponse(
            conversation_id=conv_id,
            conversation_title=conv_title,
            user_message_id=user_msg_id,
            assistant_message_id=assistant_msg_id,
            answer=assistant_content,
            grounded=rag_res.has_evidence,
            citations=citation_outs,
            provider=rag_res.provider_name,
            model_name=rag_res.model_name,
            latency_ms=rag_res.latency_ms,
            input_tokens=rag_res.input_tokens,
            output_tokens=rag_res.output_tokens,
            context_truncated=rag_res.context_truncated,
            created_at=assistant_created_at,
        )


@chat_router.get("/conversations", response_model=ConversationListResponse)
def list_my_conversations(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> ConversationListResponse:
    """List paginated active conversations from the authenticated employee's dedicated tenant DB."""
    with _lease_chat_tenant(request, session, current_user.id) as tenant:
        session.commit()
        with tenant.session_factory() as tenant_session:
            base_filter = (
                TenantConversation.employee_id == current_user.id,
                TenantConversation.deleted_at.is_(None),
            )
            total = int(
                tenant_session.scalar(select(func.count()).select_from(TenantConversation).where(*base_filter)) or 0
            )
            rows = tenant_session.scalars(
                select(TenantConversation)
                .where(*base_filter)
                .order_by(TenantConversation.updated_at.desc(), TenantConversation.id.asc())
                .limit(limit)
                .offset(offset)
            ).all()

            items: list[ConversationSummary] = []
            for conv in rows:
                msg_count = int(
                    tenant_session.scalar(
                        select(func.count())
                        .select_from(TenantMessage)
                        .where(TenantMessage.conversation_id == conv.id)
                    )
                    or 0
                )
                items.append(
                    ConversationSummary(
                        id=conv.id,
                        title=conv.title,
                        message_count=msg_count,
                        created_at=conv.created_at,
                        updated_at=conv.updated_at,
                    )
                )
            return ConversationListResponse(items=items, total=total)


@chat_router.get("/conversations/{conversation_id}", response_model=ConversationDetailResponse)
def get_my_conversation(
    conversation_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> ConversationDetailResponse:
    """Return an owned active conversation and its chronological messages/citations from tenant DB."""
    with _lease_chat_tenant(request, session, current_user.id) as tenant:
        session.commit()
        with tenant.session_factory() as tenant_session:
            conv = _get_owned_active_conversation(
                tenant_session,
                conversation_id,
                current_user.id,
                with_messages=True,
            )
            return ConversationDetailResponse(
                id=conv.id,
                title=conv.title,
                created_at=conv.created_at,
                updated_at=conv.updated_at,
                messages=build_chat_messages_out(conv.messages, owner_user_id=current_user.id),
            )


@chat_router.patch("/conversations/{conversation_id}", response_model=ConversationSummary)
def update_my_conversation(
    conversation_id: uuid.UUID,
    body: ConversationUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> ConversationSummary:
    """Allow an employee to rename their own non-deleted conversation inside their tenant DB."""
    with _lease_chat_tenant(request, session, current_user.id) as tenant:
        session.commit()
        with tenant.session_factory() as tenant_session:
            conv = _get_owned_active_conversation(tenant_session, conversation_id, current_user.id)
            conv.title = body.title
            conv.updated_at = utcnow()
            tenant_session.commit()
            msg_count = int(
                tenant_session.scalar(
                    select(func.count())
                    .select_from(TenantMessage)
                    .where(TenantMessage.conversation_id == conv.id)
                )
                or 0
            )
            return ConversationSummary(
                id=conv.id,
                title=conv.title,
                message_count=msg_count,
                created_at=conv.created_at,
                updated_at=conv.updated_at,
            )


@chat_router.delete("/conversations/{conversation_id}", response_model=ConversationDeleteResponse)
def soft_delete_my_conversation(
    conversation_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> ConversationDeleteResponse:
    """Soft-delete conversation inside tenant DB while keeping redacted audit metadata in control plane."""
    with _lease_chat_tenant(request, session, current_user.id) as tenant:
        now = utcnow()
        with tenant.session_factory() as tenant_session:
            conv = _get_owned_active_conversation(tenant_session, conversation_id, current_user.id)
            conv.deleted_at = now
            conv.updated_at = now
            tenant_session.commit()

    session.add(
        AuditLog(
            actor_user_id=current_user.id,
            action="conversation.soft_deleted",
            target_type="conversation",
            target_id=str(conversation_id),
            metadata_json=sanitize_audit_metadata({"employee_id": str(current_user.id)}),
        )
    )
    session.commit()

    return ConversationDeleteResponse(
        deleted=True,
        id=conversation_id,
        deleted_at=now,
        retained_for_admin_audit=True,
        detail=(
            "Conversation removed from your view. Messages and citations remain retained inside your "
            "isolated workspace for authorized administrative audit."
        ),
    )


@chat_router.post(
    "/messages/{message_id}/feedback",
    response_model=FeedbackOut,
    status_code=status.HTTP_201_CREATED,
)
def submit_message_feedback(
    message_id: uuid.UUID,
    body: FeedbackSubmitRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> FeedbackOut:
    """Submit helpful/unhelpful feedback on an owned assistant message inside the tenant DB."""
    with _lease_chat_tenant(request, session, current_user.id) as tenant:
        with tenant.session_factory() as tenant_session:
            row = tenant_session.execute(
                select(TenantMessage, TenantConversation)
                .join(TenantConversation, TenantMessage.conversation_id == TenantConversation.id)
                .where(
                    TenantMessage.id == message_id,
                    TenantConversation.employee_id == current_user.id,
                    TenantConversation.deleted_at.is_(None),
                )
            ).first()
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Message not found.",
                )
            msg, conv = row
            if msg.role != "assistant":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Feedback can only be submitted for assistant responses.",
                )

            existing = tenant_session.scalar(
                select(TenantFeedback).where(
                    TenantFeedback.message_id == msg.id,
                    TenantFeedback.employee_id == current_user.id,
                )
            )
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Feedback has already been submitted for this response.",
                )

            fb = TenantFeedback(
                message_id=msg.id,
                employee_id=current_user.id,
                rating=body.rating,
                reason=body.reason,
            )
            tenant_session.add(fb)
            try:
                tenant_session.commit()
            except IntegrityError as exc:
                tenant_session.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Feedback has already been submitted for this response.",
                ) from exc
            conv_id = conv.id
            msg_id = msg.id
            fb_out = to_feedback_out(fb)

    # Update central aggregate telemetry rating only (never stores feedback text/reason).
    session.execute(
        update(UsageEvent)
        .where(
            UsageEvent.employee_id == current_user.id,
            UsageEvent.message_id == msg_id,
        )
        .values(feedback_rating=body.rating)
    )
    session.add(
        AuditLog(
            actor_user_id=current_user.id,
            action="feedback.submitted",
            target_type="message",
            target_id=str(msg_id),
            metadata_json=sanitize_audit_metadata(
                {"conversation_id": str(conv_id), "rating": body.rating}
            ),
        )
    )
    session.commit()
    return fb_out


@chat_router.get("/messages/{message_id}/citations", response_model=MessageCitationsResponse)
def get_message_citations(
    message_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> MessageCitationsResponse:
    """Return citation snapshots for a specific message inside the authenticated employee's tenant DB."""
    with _lease_chat_tenant(request, session, current_user.id) as tenant:
        session.commit()
        with tenant.session_factory() as tenant_session:
            msg = tenant_session.scalar(
                select(TenantMessage)
                .join(TenantConversation, TenantMessage.conversation_id == TenantConversation.id)
                .options(selectinload(TenantMessage.citations))
                .where(
                    TenantMessage.id == message_id,
                    TenantConversation.employee_id == current_user.id,
                    TenantConversation.deleted_at.is_(None),
                )
            )
            if msg is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Message not found.",
                )
            return MessageCitationsResponse(
                message_id=msg.id,
                citations=[to_citation_out(c) for c in msg.citations],
            )


@chat_router.delete("/me/data", response_model=DataDeletionCountsOut)
def delete_my_personal_data(
    request: Request,
    dry_run: bool = Query(default=True),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_db_session),
) -> DataDeletionCountsOut:
    """Employee self-service dry-run preview or idempotent permanent purge of tenant chats & memories."""
    if current_user.role != "employee":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-service tenant data purge is restricted to employee accounts.",
        )
    settings: BackendSettings = request.app.state.settings
    tenant_manager = getattr(request.app.state, "tenant_client_manager", None)
    try:
        summary = purge_employee_self_service_data(
            session,
            employee=current_user,
            settings=settings,
            tenant_manager=tenant_manager,
            dry_run=dry_run,
        )
    except TenantDataPurgeUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Employee data store is unavailable; no data was deleted. Please retry or contact an administrator.",
        ) from exc
    return DataDeletionCountsOut(**summary.to_dict())

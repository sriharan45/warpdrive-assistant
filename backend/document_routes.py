"""Admin-only document upload, listing, status, re-indexing, and deletion APIs (Phase 22)."""

from __future__ import annotations

from pathlib import Path
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.auth_dependencies import require_admin
from backend.config import BackendSettings
from backend.database import get_db_session
from backend.document_schemas import (
    DocumentDeleteResponse,
    DocumentListResponse,
    DocumentStatusResponse,
    DocumentSummary,
)
from backend.embeddings import EmbeddingError, EmbeddingProvider
from backend.ingestion import ExtractionError, chunk_extracted_pages, extract_document_pages
from backend.models import AuditLog, Document, DocumentChunk, User, utcnow
from backend.security import sanitize_audit_metadata
from backend.storage import (
    DocumentStorageProvider,
    InvalidUploadError,
    StorageError,
    UploadTooLargeError,
    build_safe_storage_key,
    content_type_for_extension,
    validate_upload_file,
)


document_router = APIRouter(prefix="/api/admin/documents", tags=["admin-documents"])


def _get_storage_or_503(request: Request) -> DocumentStorageProvider:
    storage = getattr(request.app.state, "document_storage", None)
    storage_err = getattr(request.app.state, "storage_error", None)
    if storage is None or storage_err is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Document storage service is unavailable.",
        )
    return storage


def _get_embedder_or_503(request: Request) -> EmbeddingProvider:
    embedder = getattr(request.app.state, "embedding_provider", None)
    emb_err = getattr(request.app.state, "embedding_error", None)
    if embedder is None or emb_err is not None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Embedding service is unavailable.",
        )
    return embedder


def _doc_chunk_count(session: Session, document_id: uuid.UUID) -> int:
    count = session.scalar(
        select(func.count()).select_from(DocumentChunk).where(DocumentChunk.document_id == document_id)
    )
    return int(count or 0)


def _to_document_summary(session: Session, doc: Document, chunk_count: int | None = None) -> DocumentSummary:
    resolved_count = chunk_count if chunk_count is not None else _doc_chunk_count(session, doc.id)
    return DocumentSummary(
        id=doc.id,
        title=doc.title,
        original_filename=doc.original_filename,
        file_type=doc.file_type,  # type: ignore[arg-type]
        file_size=doc.file_size,
        checksum=doc.checksum,
        status=doc.status,  # type: ignore[arg-type]
        chunk_count=resolved_count,
        uploaded_by=doc.uploaded_by,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        indexed_at=doc.indexed_at,
        error_message=doc.error_message,
    )


def _sanitize_processing_error(exc: Exception) -> str:
    msg = str(exc).strip() or type(exc).__name__
    return msg[:400]


def _run_indexing_pipeline(
    session: Session,
    doc: Document,
    raw_bytes: bytes,
    embedder: EmbeddingProvider,
    settings: BackendSettings,
) -> int:
    """Extract, chunk, embed, and atomically replace document_chunks for one document."""
    doc.status = "processing"
    doc.error_message = None
    doc.updated_at = utcnow()
    session.flush()

    pages = extract_document_pages(raw_bytes, file_type=doc.file_type)
    chunks = chunk_extracted_pages(
        pages,
        document_id=doc.id,
        title=doc.title,
        original_filename=doc.original_filename,
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    emb_result = embedder.embed_texts([c.content for c in chunks], task_type="document")

    # Replace existing chunks cleanly in the same transaction to prevent duplicate chunks.
    session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
    for chunk_data, vec in zip(chunks, emb_result.vectors):
        session.add(
            DocumentChunk(
                document_id=doc.id,
                chunk_index=chunk_data.chunk_index,
                content=chunk_data.content,
                embedding=vec,
                token_count=chunk_data.token_count,
                metadata_json=chunk_data.metadata,
            )
        )

    now = utcnow()
    doc.status = "indexed"
    doc.indexed_at = now
    doc.updated_at = now
    doc.error_message = None
    session.flush()
    return len(chunks)


def _audit_doc(
    session: Session,
    actor: User,
    action: str,
    doc: Document,
    extra: dict | None = None,
) -> None:
    meta = {
        "document_id": str(doc.id),
        "title": doc.title,
        "file_type": doc.file_type,
        "status": doc.status,
        **(extra or {}),
    }
    session.add(
        AuditLog(
            actor_user_id=actor.id,
            action=action,
            target_type="document",
            target_id=str(doc.id),
            metadata_json=sanitize_audit_metadata(meta),
        )
    )


@document_router.post("/upload", response_model=DocumentSummary, status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    replace_existing: bool = Form(default=False),
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> DocumentSummary:
    """Admin-only upload of PDF/DOCX/TXT, validating type/size and indexing chunks."""
    settings: BackendSettings = request.app.state.settings
    storage = _get_storage_or_503(request)
    embedder = _get_embedder_or_503(request)

    raw_bytes = await file.read()
    try:
        file_type, safe_filename, checksum = validate_upload_file(
            filename=file.filename,
            data=raw_bytes,
            max_bytes=settings.max_upload_file_bytes,
        )
    except UploadTooLargeError as exc:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)) from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    resolved_title = title.strip() if isinstance(title, str) and title.strip() else Path(safe_filename).stem
    resolved_title = resolved_title[:300]

    existing_active = session.scalar(
        select(Document).where(Document.checksum == checksum, Document.status != "deleted")
    )
    if existing_active is not None and not replace_existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A document with identical content already exists.",
        )

    old_storage_key: str | None = None
    if existing_active is not None:
        doc = existing_active
        old_storage_key = doc.storage_key
        doc.title = resolved_title
        doc.original_filename = safe_filename
        doc.file_type = file_type
        doc.file_size = len(raw_bytes)
        doc.checksum = checksum
        doc.status = "uploaded"
        doc.uploaded_by = admin_user.id
        doc.error_message = None
        new_key = build_safe_storage_key(doc.id, checksum, file_type)
        doc.storage_key = new_key
    else:
        doc_id = uuid.uuid4()
        new_key = build_safe_storage_key(doc_id, checksum, file_type)
        doc = Document(
            id=doc_id,
            title=resolved_title,
            original_filename=safe_filename,
            storage_key=new_key,
            file_type=file_type,
            file_size=len(raw_bytes),
            checksum=checksum,
            status="uploaded",
            uploaded_by=admin_user.id,
        )
        session.add(doc)

    wrote_new_object = False
    try:
        if old_storage_key == new_key and storage.exists(new_key):
            wrote_new_object = False
        else:
            storage.put_bytes(
                new_key,
                raw_bytes,
                content_type=content_type_for_extension(file_type),
            )
            wrote_new_object = True
    except StorageError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to store document object.",
        ) from exc

    chunk_count = 0
    try:
        session.flush()
        chunk_count = _run_indexing_pipeline(
            session=session,
            doc=doc,
            raw_bytes=raw_bytes,
            embedder=embedder,
            settings=settings,
        )
        _audit_doc(
            session,
            admin_user,
            action="document.replaced_and_indexed" if existing_active is not None else "document.uploaded_and_indexed",
            doc=doc,
            extra={"chunk_count": chunk_count},
        )
        session.commit()
        if hasattr(storage, "link_document"):
            storage.link_document(new_key, doc.id)
    except (ExtractionError, EmbeddingError, ValueError) as exc:
        session.rollback()
        # Persist failed document status cleanly so admin can inspect error_message and retry.
        err_text = _sanitize_processing_error(exc)
        if existing_active is None:
            failed_doc = Document(
                id=doc.id,
                title=resolved_title,
                original_filename=safe_filename,
                storage_key=new_key,
                file_type=file_type,
                file_size=len(raw_bytes),
                checksum=checksum,
                status="failed",
                uploaded_by=admin_user.id,
                error_message=err_text,
            )
            session.add(failed_doc)
            session.flush()
            doc = failed_doc
        else:
            refetched = session.scalar(select(Document).where(Document.id == doc.id))
            if refetched is not None:
                session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == refetched.id))
                refetched.status = "failed"
                refetched.error_message = err_text
                refetched.updated_at = utcnow()
                doc = refetched
        _audit_doc(session, admin_user, action="document.index_failed", doc=doc, extra={"error": err_text})
        session.commit()
        if hasattr(storage, "link_document"):
            storage.link_document(new_key, doc.id)
        return _to_document_summary(session, doc, chunk_count=0)
    except Exception:
        session.rollback()
        if wrote_new_object:
            try:
                storage.delete_object(new_key)
            except Exception:
                pass
        raise

    if old_storage_key and old_storage_key != new_key:
        try:
            storage.delete_object(old_storage_key)
        except Exception:
            pass

    return _to_document_summary(session, doc, chunk_count=chunk_count)


@document_router.get("", response_model=DocumentListResponse)
def list_documents(
    status_filter: str | None = Query(default=None, alias="status"),
    file_type: str | None = Query(default=None),
    include_deleted: bool = Query(default=False),
    search: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> DocumentListResponse:
    """List managed documents for Admin Portal with filtering and chunk counts."""
    stmt = select(Document)
    count_stmt = select(func.count()).select_from(Document)

    if status_filter is not None:
        if status_filter not in {"uploaded", "processing", "indexed", "failed", "deleted"}:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid status filter.")
        stmt = stmt.where(Document.status == status_filter)
        count_stmt = count_stmt.where(Document.status == status_filter)
    elif not include_deleted:
        stmt = stmt.where(Document.status != "deleted")
        count_stmt = count_stmt.where(Document.status != "deleted")

    if file_type is not None:
        if file_type not in {"pdf", "docx", "txt"}:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid file_type filter.")
        stmt = stmt.where(Document.file_type == file_type)
        count_stmt = count_stmt.where(Document.file_type == file_type)

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(Document.title.ilike(pattern) | Document.original_filename.ilike(pattern))
        count_stmt = count_stmt.where(Document.title.ilike(pattern) | Document.original_filename.ilike(pattern))

    total = int(session.scalar(count_stmt) or 0)
    docs = session.scalars(
        stmt.order_by(Document.updated_at.desc(), Document.id.asc()).limit(limit).offset(offset)
    ).all()

    items = [_to_document_summary(session, d) for d in docs]
    return DocumentListResponse(items=items, total=total)


@document_router.get("/{document_id}", response_model=DocumentSummary)
def get_document(
    document_id: uuid.UUID,
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> DocumentSummary:
    """Retrieve metadata for a single document."""
    doc = session.scalar(select(Document).where(Document.id == document_id))
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    return _to_document_summary(session, doc)


@document_router.get("/{document_id}/status", response_model=DocumentStatusResponse)
def get_document_status(
    document_id: uuid.UUID,
    _admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> DocumentStatusResponse:
    """Return lightweight document processing status for polling."""
    doc = session.scalar(select(Document).where(Document.id == document_id))
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    return DocumentStatusResponse(
        id=doc.id,
        status=doc.status,  # type: ignore[arg-type]
        chunk_count=_doc_chunk_count(session, doc.id),
        indexed_at=doc.indexed_at,
        updated_at=doc.updated_at,
        error_message=doc.error_message,
    )


@document_router.post("/{document_id}/reindex", response_model=DocumentSummary)
def reindex_document(
    request: Request,
    document_id: uuid.UUID,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> DocumentSummary:
    """Reload stored binary, re-extract, re-chunk, and atomically replace document vectors."""
    settings: BackendSettings = request.app.state.settings
    storage = _get_storage_or_503(request)
    embedder = _get_embedder_or_503(request)

    doc = session.scalar(select(Document).where(Document.id == document_id))
    if doc is None or doc.status == "deleted":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    try:
        raw_bytes = storage.get_bytes(doc.storage_key)
    except (FileNotFoundError, StorageError) as exc:
        err_text = "Stored source document binary could not be retrieved."
        doc.status = "failed"
        doc.error_message = err_text
        doc.updated_at = utcnow()
        _audit_doc(session, admin_user, action="document.reindex_failed", doc=doc, extra={"error": err_text})
        session.commit()
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=err_text) from exc

    try:
        chunk_count = _run_indexing_pipeline(
            session=session,
            doc=doc,
            raw_bytes=raw_bytes,
            embedder=embedder,
            settings=settings,
        )
        _audit_doc(session, admin_user, action="document.reindexed", doc=doc, extra={"chunk_count": chunk_count})
        session.commit()
        return _to_document_summary(session, doc, chunk_count=chunk_count)
    except (ExtractionError, EmbeddingError, ValueError) as exc:
        session.rollback()
        err_text = _sanitize_processing_error(exc)
        refetched = session.scalar(select(Document).where(Document.id == document_id))
        assert refetched is not None
        session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == refetched.id))
        refetched.status = "failed"
        refetched.error_message = err_text
        refetched.updated_at = utcnow()
        _audit_doc(session, admin_user, action="document.reindex_failed", doc=refetched, extra={"error": err_text})
        session.commit()
        return _to_document_summary(session, refetched, chunk_count=0)


@document_router.delete("/{document_id}", response_model=DocumentDeleteResponse)
def delete_document(
    request: Request,
    document_id: uuid.UUID,
    admin_user: User = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> DocumentDeleteResponse:
    """Mark document deleted, delete all associated chunks, and remove stored raw file."""
    storage = _get_storage_or_503(request)

    doc = session.scalar(select(Document).where(Document.id == document_id))
    if doc is None or doc.status == "deleted":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    removed_result = session.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
    chunks_removed = int(removed_result.rowcount or 0)
    storage_key = doc.storage_key

    doc.status = "deleted"
    doc.error_message = None
    doc.updated_at = utcnow()
    _audit_doc(
        session,
        admin_user,
        action="document.deleted",
        doc=doc,
        extra={"chunks_removed": chunks_removed},
    )
    try:
        if getattr(storage, "provider_name", None) == "neon_db":
            storage.delete_object(storage_key, session=session)
        else:
            storage.delete_object(storage_key)
    except StorageError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to delete stored document binary.",
        ) from exc

    session.commit()

    return DocumentDeleteResponse(
        deleted=True,
        id=doc.id,
        chunks_removed=chunks_removed,
    )

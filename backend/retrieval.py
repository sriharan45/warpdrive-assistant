"""pgvector similarity search and isolated test retrieval engine (Phase 22)."""

from __future__ import annotations

from typing import Any
import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import cast, select
from sqlalchemy.orm import Session

from backend.embeddings import EMBEDDING_DIM, EmbeddingProvider, cosine_similarity
from backend.models import Document, DocumentChunk
from backend.rag_context import RetrievedChunk


class VectorRetriever:
    """Retrieves top-k relevant indexed document chunks via pgvector or SQLite cosine similarity."""

    def __init__(self, embedding_provider: EmbeddingProvider) -> None:
        self.embedding_provider = embedding_provider

    def retrieve(
        self,
        session: Session,
        query: str,
        *,
        top_k: int = 5,
        min_similarity: float = 0.0,
        document_ids: list[uuid.UUID] | None = None,
        file_type: str | None = None,
        page_number: int | None = None,
    ) -> list[RetrievedChunk]:
        """Embed query and retrieve ranked active document chunks matching filters."""
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Retrieval query must not be empty or whitespace-only.")
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
            raise ValueError(f"'top_k' must be a positive integer, got {top_k!r}.")
        if isinstance(min_similarity, bool) or not isinstance(min_similarity, (int, float)):
            raise ValueError(f"'min_similarity' must be numeric, got {min_similarity!r}.")
        if not (-1.0 <= float(min_similarity) <= 1.0):
            raise ValueError(f"'min_similarity' must be in [-1.0, 1.0], got {min_similarity!r}.")

        query_vec = self.embedding_provider.embed_query(query.strip())

        stmt = (
            select(DocumentChunk, Document)
            .join(Document, DocumentChunk.document_id == Document.id)
            .where(Document.status == "indexed")
        )
        if document_ids is not None:
            if not document_ids:
                return []
            stmt = stmt.where(Document.id.in_(document_ids))
        if file_type is not None:
            stmt = stmt.where(Document.file_type == file_type)

        bind = session.get_bind()
        is_postgres = bind is not None and bind.dialect.name == "postgresql"

        if is_postgres and page_number is None:
            dist_expr = cast(
                DocumentChunk.embedding,
                Vector(self.embedding_provider.dimensions or EMBEDDING_DIM),
            ).cosine_distance(query_vec)
            pg_stmt = (
                select(DocumentChunk, Document, (1.0 - dist_expr).label("similarity"))
                .join(Document, DocumentChunk.document_id == Document.id)
                .where(Document.status == "indexed")
            )
            if document_ids is not None:
                pg_stmt = pg_stmt.where(Document.id.in_(document_ids))
            if file_type is not None:
                pg_stmt = pg_stmt.where(Document.file_type == file_type)
            pg_stmt = (
                pg_stmt.where((1.0 - dist_expr) >= float(min_similarity))
                .order_by(dist_expr.asc(), Document.id.asc(), DocumentChunk.chunk_index.asc())
                .limit(top_k)
            )
            rows = session.execute(pg_stmt).all()
            return [
                self._to_retrieved_chunk(chunk, doc, float(sim))
                for chunk, doc, sim in rows
            ]

        rows = session.execute(stmt).all()
        candidates: list[RetrievedChunk] = []
        for chunk, doc in rows:
            meta = chunk.metadata_json or {}
            if page_number is not None and meta.get("page_number") != page_number:
                continue
            sim = cosine_similarity(query_vec, list(chunk.embedding))
            if sim >= float(min_similarity):
                candidates.append(self._to_retrieved_chunk(chunk, doc, sim))

        candidates.sort(
            key=lambda item: (-item.similarity_score, item.document_id, item.chunk_index)
        )
        return candidates[:top_k]

    @staticmethod
    def _to_retrieved_chunk(
        chunk: DocumentChunk,
        doc: Document,
        similarity: float,
    ) -> RetrievedChunk:
        meta: dict[str, Any] = chunk.metadata_json or {}
        raw_page = meta.get("page_number")
        page_num = int(raw_page) if isinstance(raw_page, int) and not isinstance(raw_page, bool) else None
        raw_heading = meta.get("section_heading")
        section_heading = str(raw_heading) if raw_heading else None

        return RetrievedChunk(
            chunk_id=str(chunk.id),
            document_id=str(doc.id),
            title=doc.title,
            original_filename=doc.original_filename,
            chunk_index=chunk.chunk_index,
            page_number=page_num,
            section_heading=section_heading,
            content=chunk.content,
            similarity_score=round(float(similarity), 6),
        )

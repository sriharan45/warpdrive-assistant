"""Conservative deterministic multi-intent query decomposition and evidence merging."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence

from backend.rag_context import RetrievedChunk


_MAX_INTENTS = 3
logger = logging.getLogger(__name__)
_SPLIT_PATTERNS = (
    re.compile(r"\s*;\s*"),
    re.compile(r"\s*,\s*and\s+(?=(?:how|what|when|where|which|who|why|can|could|should|do|does|is|are)\b)", re.I),
    re.compile(r"\s+also\s+", re.I),
)


def decompose_query(question: str, *, max_intents: int = _MAX_INTENTS) -> list[str]:
    """Split only clearly signposted independent requests; otherwise preserve the original."""
    original = " ".join((question or "").split())
    if not original:
        return []
    if max_intents < 1:
        raise ValueError("max_intents must be positive")

    parts = [original]
    for pattern in _SPLIT_PATTERNS:
        expanded: list[str] = []
        for part in parts:
            expanded.extend(piece.strip(" ,") for piece in pattern.split(part) if piece.strip(" ,"))
        parts = expanded
        if len(parts) > max_intents:
            return [original]

    # "and" is considered a boundary only when the right side begins a new explicit request.
    expanded = []
    for part in parts:
        conjunction_parts = re.split(
            r"\s+and\s+(?=(?:how|what|when|where|which|who|why|can|could|should|do|does|is|are)\b)",
            part,
            flags=re.IGNORECASE,
        )
        expanded.extend(piece.strip(" ,") for piece in conjunction_parts if piece.strip(" ,"))
    if len(expanded) > max_intents or len(expanded) <= 1:
        return [original]
    if any(len(item.split()) < 3 for item in expanded):
        return [original]
    return expanded


def merge_retrieved_chunks(
    chunks_by_intent: Sequence[Sequence[RetrievedChunk]],
    *,
    limit: int,
) -> list[RetrievedChunk]:
    """Merge per-intent candidates, deduplicate by chunk ID, and sort deterministically."""
    if limit < 1:
        raise ValueError("limit must be positive")
    unique: dict[str, RetrievedChunk] = {}
    for chunks in chunks_by_intent:
        for chunk in chunks:
            current = unique.get(chunk.chunk_id)
            if current is None or chunk.similarity_score > current.similarity_score:
                unique[chunk.chunk_id] = chunk
    return sorted(
        unique.values(),
        key=lambda item: (-item.similarity_score, item.document_id, item.chunk_index, item.chunk_id),
    )[:limit]


def retrieve_multi_intent(
    retriever,
    session,
    question: str,
    *,
    top_k: int,
    min_similarity: float,
) -> tuple[list[RetrievedChunk], list[str], list[int]]:
    """Retrieve each intent independently; retain successful evidence on partial failure.

    Only intent indexes are logged. Query text and retrieved document content are never logged.
    If every retrieval fails, re-raise the first error rather than disguising an outage as no evidence.
    """
    intent_queries = decompose_query(question)
    if not intent_queries:
        return [], [], []
    chunks_by_intent: list[list[RetrievedChunk]] = []
    failed_intents: list[int] = []
    first_error: Exception | None = None
    for index, intent_query in enumerate(intent_queries):
        try:
            chunks_by_intent.append(
                retriever.retrieve(
                    session,
                    intent_query,
                    top_k=top_k,
                    min_similarity=min_similarity,
                )
            )
        except Exception as exc:
            failed_intents.append(index)
            if first_error is None:
                first_error = exc
            logger.warning("RAG intent retrieval failed (intent_index=%d)", index)
    if not chunks_by_intent and first_error is not None:
        raise first_error
    return (
        merge_retrieved_chunks(chunks_by_intent, limit=top_k * len(intent_queries)),
        intent_queries,
        failed_intents,
    )


__all__ = ["decompose_query", "merge_retrieved_chunks", "retrieve_multi_intent"]

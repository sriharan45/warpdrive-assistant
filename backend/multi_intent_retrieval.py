"""Conservative deterministic multi-intent query decomposition and evidence merging."""

from __future__ import annotations

import re
from collections.abc import Sequence

from backend.rag_context import RetrievedChunk


_MAX_INTENTS = 3
_SPLIT_PATTERNS = (
    re.compile(r"\s*;\s*"),
    re.compile(r"\s*,\s*(?=(?:and\s+)?(?:how|what|when|where|which|who|why|can|could|should|do|does|is|are)\b)", re.I),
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


__all__ = ["decompose_query", "merge_retrieved_chunks"]

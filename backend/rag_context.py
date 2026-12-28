"""Safe RAG context assembly, deduplication, and citation formatting (Phase 22)."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import html
import re


@dataclass(frozen=True)
class RetrievedChunk:
    """Single retrieved chunk with score and source citation metadata."""

    chunk_id: str
    document_id: str
    title: str
    original_filename: str
    chunk_index: int
    page_number: int | None
    section_heading: str | None
    content: str
    similarity_score: float


@dataclass(frozen=True)
class CitationItem:
    """Structured source citation passed to API responses / future answer generators."""

    document_id: str
    chunk_id: str
    title: str
    original_filename: str
    page_number: int | None
    chunk_index: int
    section_heading: str | None
    similarity_score: float
    snippet: str


@dataclass(frozen=True)
class BuiltRAGContext:
    """Prepared RAG evidence block with explicit truncation and no-evidence indicators."""

    context_text: str
    has_evidence: bool
    no_evidence_reason: str | None
    included_chunks: list[RetrievedChunk]
    dropped_chunks_count: int
    context_truncated: bool
    total_context_chars: int
    max_context_chars: int
    citations: list[CitationItem]


def _escape_untrusted_xml(text: str) -> str:
    """Neutralize XML/tag markers inside untrusted document chunks to harden prompt boundaries."""
    cleaned = "".join(ch for ch in text if ch in {"\n", "\t"} or ord(ch) >= 32)
    return html.escape(cleaned, quote=False)


def _normalize_for_dedup(text: str) -> str:
    collapsed = re.sub(r"\s+", " ", text.strip().lower())
    return collapsed.rstrip(" .,:;")


def _is_redundant_chunk(
    norm_text: str,
    seen_hashes: set[str],
    seen_normalized_texts: list[str],
) -> bool:
    """Return True for exact normalized duplicates or near-exact subset copies."""
    norm_hash = hashlib.sha256(norm_text.encode("utf-8")).hexdigest()
    if norm_hash in seen_hashes:
        return True
    # Only drop a strict subset when it represents virtually the entire chunk verbatim (>= 40 chars)
    # so legitimate overlapping sliding chunks (e.g., 100-char sentence overlaps) remain distinct.
    if len(norm_text) >= 40:
        for existing in seen_normalized_texts:
            if norm_text in existing:
                return True
    return False


def build_rag_context(
    retrieved_chunks: list[RetrievedChunk],
    *,
    max_context_chars: int = 3000,
    max_chunks: int = 5,
    snippet_chars: int = 1200,
) -> BuiltRAGContext:
    """Combine retrieved chunks safely within char/chunk caps while recording any truncation."""
    if isinstance(max_context_chars, bool) or not isinstance(max_context_chars, int) or max_context_chars < 100:
        raise ValueError(f"'max_context_chars' must be >= 100, got {max_context_chars!r}.")
    if isinstance(max_chunks, bool) or not isinstance(max_chunks, int) or max_chunks < 1:
        raise ValueError(f"'max_chunks' must be >= 1, got {max_chunks!r}.")

    if not retrieved_chunks:
        return BuiltRAGContext(
            context_text="",
            has_evidence=False,
            no_evidence_reason="No retrieved chunks met the minimum relevance threshold.",
            included_chunks=[],
            dropped_chunks_count=0,
            context_truncated=False,
            total_context_chars=0,
            max_context_chars=max_context_chars,
            citations=[],
        )

    seen_content_hashes: set[str] = set()
    seen_normalized_texts: list[str] = []
    included: list[RetrievedChunk] = []
    citations: list[CitationItem] = []
    blocks: list[str] = []
    dropped_count = 0
    total_chars = 0

    for chunk in retrieved_chunks:
        norm_text = _normalize_for_dedup(chunk.content)
        norm_hash = hashlib.sha256(norm_text.encode("utf-8")).hexdigest()
        if _is_redundant_chunk(norm_text, seen_content_hashes, seen_normalized_texts):
            continue

        if len(included) >= max_chunks:
            dropped_count += 1
            continue

        safe_title = html.escape(chunk.title, quote=True)
        page_attr = f' page="{chunk.page_number}"' if chunk.page_number is not None else ""
        heading_attr = (
            f' section="{html.escape(chunk.section_heading, quote=True)}"'
            if chunk.section_heading
            else ""
        )
        block = (
            f'<document_excerpt index="{len(included) + 1}" '
            f'doc_id="{chunk.document_id}" title="{safe_title}"{page_attr}{heading_attr}>\n'
            f"{_escape_untrusted_xml(chunk.content)}\n"
            "</document_excerpt>"
        )

        separator_len = 2 if blocks else 0
        if total_chars + separator_len + len(block) > max_context_chars:
            dropped_count += 1
            continue

        seen_content_hashes.add(norm_hash)
        seen_normalized_texts.append(norm_text)
        blocks.append(block)
        included.append(chunk)
        total_chars += separator_len + len(block)

        raw_snippet = re.sub(r"\s+", " ", chunk.content).strip()
        if len(raw_snippet) > snippet_chars:
            cutoff = raw_snippet.rfind(" ", 0, max(1, snippet_chars - 3))
            if cutoff < snippet_chars // 2:
                cutoff = max(1, snippet_chars - 3)
            snippet = raw_snippet[:cutoff].rstrip() + "..."
        else:
            snippet = raw_snippet
        citations.append(
            CitationItem(
                document_id=chunk.document_id,
                chunk_id=chunk.chunk_id,
                title=chunk.title,
                original_filename=chunk.original_filename,
                page_number=chunk.page_number,
                chunk_index=chunk.chunk_index,
                section_heading=chunk.section_heading,
                similarity_score=round(float(chunk.similarity_score), 4),
                snippet=snippet,
            )
        )

    context_text = "\n\n".join(blocks)
    if not included:
        return BuiltRAGContext(
            context_text="",
            has_evidence=False,
            no_evidence_reason="Retrieved chunks exceeded configured max_context_chars limit.",
            included_chunks=[],
            dropped_chunks_count=dropped_count,
            context_truncated=True,
            total_context_chars=0,
            max_context_chars=max_context_chars,
            citations=[],
        )

    return BuiltRAGContext(
        context_text=context_text,
        has_evidence=True,
        no_evidence_reason=None,
        included_chunks=included,
        dropped_chunks_count=dropped_count,
        context_truncated=dropped_count > 0,
        total_context_chars=len(context_text),
        max_context_chars=max_context_chars,
        citations=citations,
    )

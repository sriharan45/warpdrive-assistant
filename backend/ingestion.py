"""Document text extraction (PDF/DOCX/TXT) and boundary-safe chunking (Phase 22)."""

from __future__ import annotations

from dataclasses import dataclass
import io
import re
from typing import Any
import uuid


_SECTION_LINE_RE = re.compile(r"^(?:\d+(?:\.\d+)*[.)]\s+.+|#+\s+.+|[A-Z][A-Za-z0-9 /&,\-]{2,60}:)$")


class ExtractionError(ValueError):
    """Raised when uploaded document bytes cannot yield valid text."""


@dataclass(frozen=True)
class ExtractedPage:
    """Normalized extracted text block preserving optional page and heading metadata."""

    page_number: int | None
    text: str
    section_heading: str | None = None
    extractor: str = ""


@dataclass(frozen=True)
class DocumentChunkData:
    """Chunk output ready for embedding and DB persistence."""

    chunk_index: int
    content: str
    page_number: int | None
    section_heading: str | None
    token_count: int
    metadata: dict[str, Any]


def normalize_extracted_text(text: str) -> str:
    """Strip unsafe control chars and normalize newlines/whitespace cleanly."""
    if not isinstance(text, str):
        return ""
    cleaned = text.replace("\x00", "")
    cleaned = "".join(ch for ch in cleaned if ch in {"\n", "\r", "\t"} or ord(ch) >= 32)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in cleaned.split("\n")]
    joined = "\n".join(lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return joined.strip()


def _detect_heading_in_block(block: str) -> str | None:
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if len(stripped) <= 90 and _SECTION_LINE_RE.match(stripped):
            return stripped.lstrip("#").strip()
        break
    return None


def extract_pdf_pages(data: bytes) -> list[ExtractedPage]:
    """Extract PDF page text using PyMuPDF first with pypdf fallback."""
    pages: list[ExtractedPage] = []
    pymupdf_err: Exception | None = None

    try:
        import pymupdf

        doc = pymupdf.open(stream=data, filetype="pdf")
        try:
            if getattr(doc, "needs_pass", False) or getattr(doc, "is_encrypted", False):
                raise ExtractionError("Encrypted PDF documents are not supported.")
            for page_idx in range(len(doc)):
                raw_text = doc[page_idx].get_text("text") or ""
                norm = normalize_extracted_text(raw_text)
                if norm:
                    pages.append(
                        ExtractedPage(
                            page_number=page_idx + 1,
                            text=norm,
                            section_heading=_detect_heading_in_block(norm),
                            extractor="pymupdf",
                        )
                    )
        finally:
            doc.close()

        if pages:
            return pages
    except ExtractionError:
        raise
    except Exception as exc:
        pymupdf_err = exc
        pages = []

    # Fallback to pypdf when PyMuPDF fails or returns no extractable text
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractionError("Encrypted PDF documents are not supported.")
        for page_idx, page in enumerate(reader.pages):
            raw_text = page.extract_text() or ""
            norm = normalize_extracted_text(raw_text)
            if norm:
                pages.append(
                    ExtractedPage(
                        page_number=page_idx + 1,
                        text=norm,
                        section_heading=_detect_heading_in_block(norm),
                        extractor="pypdf",
                    )
                )
    except ExtractionError:
        raise
    except Exception as exc:
        detail = f"{type(pymupdf_err).__name__}/{type(exc).__name__}" if pymupdf_err else type(exc).__name__
        raise ExtractionError(f"Corrupted or unreadable PDF document ({detail}).") from exc

    if not pages:
        raise ExtractionError("PDF document contains no extractable text.")
    return pages


def extract_docx_pages(data: bytes) -> list[ExtractedPage]:
    """Extract paragraph and table text safely from DOCX XML without executing embedded objects."""
    try:
        import docx

        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Corrupted or unreadable DOCX document ({type(exc).__name__}).") from exc

    sections: list[tuple[str | None, list[str]]] = []
    current_heading: str | None = None
    current_lines: list[str] = []

    for para in document.paragraphs:
        norm = normalize_extracted_text(para.text)
        if not norm:
            continue
        style_name = getattr(getattr(para, "style", None), "name", "") or ""
        if style_name.lower().startswith("heading"):
            if current_lines:
                sections.append((current_heading, current_lines))
                current_lines = []
            current_heading = norm[:120]
            current_lines.append(norm)
        else:
            current_lines.append(norm)

    for table in document.tables:
        for row in table.rows:
            row_cells = [normalize_extracted_text(cell.text) for cell in row.cells]
            non_empty = [c for c in row_cells if c]
            if non_empty:
                current_lines.append(" | ".join(non_empty))

    if current_lines:
        sections.append((current_heading, current_lines))

    pages: list[ExtractedPage] = []
    for heading, lines in sections:
        joined = normalize_extracted_text("\n\n".join(lines))
        if joined:
            pages.append(
                ExtractedPage(
                    page_number=None,
                    text=joined,
                    section_heading=heading or _detect_heading_in_block(joined),
                    extractor="python-docx",
                )
            )

    if not pages:
        raise ExtractionError("DOCX document contains no extractable text.")
    return pages


def extract_txt_pages(data: bytes) -> list[ExtractedPage]:
    """Decode plain text files safely and normalize whitespace."""
    if b"\x00" in data:
        raise ExtractionError("TXT file contains invalid null bytes.")

    decoded: str | None = None
    for encoding in ("utf-8", "utf-8-sig", "cp1252"):
        try:
            decoded = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue

    if decoded is None:
        raise ExtractionError("Unable to decode TXT document text.")

    norm = normalize_extracted_text(decoded)
    if not norm:
        raise ExtractionError("TXT document is empty or whitespace-only.")

    return [
        ExtractedPage(
            page_number=None,
            text=norm,
            section_heading=_detect_heading_in_block(norm),
            extractor="txt",
        )
    ]


def decode_raw_txt_preserving_formatting(data: bytes) -> str:
    """Decode original plain-text bytes while preserving original spacing, tabs, and line breaks."""
    if b"\x00" in data:
        raise ExtractionError("TXT file contains invalid null bytes.")
    for encoding in ("utf-8", "utf-8-sig", "cp1252"):
        try:
            decoded = data.decode(encoding)
            return decoded.replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            continue
    raise ExtractionError("Unable to decode original TXT document bytes.")


def extract_pdf_page_count(data: bytes) -> int | None:
    """Inspect original PDF page count safely without mutating document bytes."""
    try:
        import pymupdf

        doc = pymupdf.open(stream=data, filetype="pdf")
        try:
            if getattr(doc, "needs_pass", False) or getattr(doc, "is_encrypted", False):
                return None
            return len(doc)
        finally:
            doc.close()
    except Exception:
        pass
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return None
        return len(reader.pages)
    except Exception:
        return None


def extract_docx_preview_blocks(data: bytes) -> list[dict[str, Any]]:
    """Parse original DOCX XML body into formatted headings, runs, lists, and tables in reading order."""
    try:
        import docx
        from docx.oxml.ns import qn
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Corrupted or unreadable DOCX document ({type(exc).__name__}).") from exc

    blocks: list[dict[str, Any]] = []
    for child in document.element.body:
        tag = child.tag
        if tag == qn("w:p"):
            para = Paragraph(child, document)
            runs = [
                {
                    "text": run.text.replace("\x00", ""),
                    "bold": bool(run.bold),
                    "italic": bool(run.italic),
                    "underline": bool(run.underline),
                }
                for run in para.runs
                if run.text
            ]
            if not any(r["text"].strip() for r in runs):
                raw_fallback = (para.text or "").replace("\x00", "")
                if not raw_fallback.strip():
                    continue
                runs = [{"text": raw_fallback, "bold": False, "italic": False, "underline": False}]

            style_name = (getattr(getattr(para, "style", None), "name", "") or "").strip()
            lower_style = style_name.lower()
            if lower_style.startswith("heading"):
                level = 2
                for token in style_name.split():
                    if token.isdigit():
                        level = max(1, min(4, int(token)))
                        break
                blocks.append({"kind": "heading", "level": level, "runs": runs})
                continue

            has_num_pr = child.find(".//" + qn("w:numPr")) is not None
            if "list" in lower_style or has_num_pr:
                ordered = "number" in lower_style or "decimal" in lower_style
                blocks.append({"kind": "list_item", "ordered": ordered, "runs": runs})
                continue

            blocks.append({"kind": "paragraph", "runs": runs})
        elif tag == qn("w:tbl"):
            table = Table(child, document)
            rows: list[list[str]] = []
            for row in table.rows:
                cells = [cell.text.replace("\x00", "").strip() for cell in row.cells]
                if any(cells):
                    rows.append(cells)
            if rows:
                blocks.append({"kind": "table", "rows": rows})

    return blocks


def extract_document_pages(data: bytes, file_type: str) -> list[ExtractedPage]:
    """Dispatch document extraction by validated file type."""
    if file_type == "pdf":
        return extract_pdf_pages(data)
    if file_type == "docx":
        return extract_docx_pages(data)
    if file_type == "txt":
        return extract_txt_pages(data)
    raise ExtractionError(f"Unsupported file type for extraction: {file_type!r}")


def _split_long_text(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    """Split text cleanly along paragraph/sentence/word boundaries respecting size and overlap."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    pieces: list[str] = []
    start = 0
    total_len = len(cleaned)

    while start < total_len:
        target_end = min(total_len, start + chunk_size)
        end = target_end

        if target_end < total_len:
            min_split = start + max(1, chunk_size // 2)
            # Prefer clean break at double-newline, single-newline, sentence end, then space.
            split_pos = -1
            for sep in ("\n\n", "\n", ". ", "! ", "? ", " "):
                found = cleaned.rfind(sep, min_split, target_end)
                if found != -1:
                    split_pos = found + len(sep)
                    break
            if split_pos > start:
                end = split_pos

        segment = cleaned[start:end].strip()
        if segment:
            pieces.append(segment)

        if end >= total_len:
            break

        next_start = max(start + 1, end - chunk_overlap)
        # Align overlap rewind to start cleanly after whitespace where possible.
        if next_start > 0 and next_start < total_len and not cleaned[next_start - 1].isspace():
            ws = cleaned.find(" ", next_start, end)
            if ws != -1 and (end - ws) >= max(1, chunk_overlap // 2):
                next_start = ws + 1
        start = next_start

    return pieces


def chunk_extracted_pages(
    pages: list[ExtractedPage],
    *,
    document_id: uuid.UUID | str,
    title: str,
    original_filename: str,
    chunk_size: int = 500,
    chunk_overlap: int = 100,
) -> list[DocumentChunkData]:
    """Split extracted pages of ONE document into bounded chunks preserving rich metadata."""
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size < 50:
        raise ValueError(f"'chunk_size' must be an integer >= 50, got {chunk_size!r}.")
    if isinstance(chunk_overlap, bool) or not isinstance(chunk_overlap, int) or not (0 <= chunk_overlap < chunk_size):
        raise ValueError(f"'chunk_overlap' must be in [0, {chunk_size}), got {chunk_overlap!r}.")
    if not pages:
        raise ExtractionError("Cannot chunk zero extracted pages.")

    chunks: list[DocumentChunkData] = []
    active_heading: str | None = None
    doc_id_str = str(document_id)

    for page in pages:
        if page.section_heading:
            active_heading = page.section_heading

        # Group paragraphs inside page cleanly before sliding-window split so small paragraphs cohere.
        paragraphs = [p.strip() for p in page.text.split("\n\n") if p.strip()]
        buffered = ""

        def _flush_buffer(buf: str, heading_hint: str | None) -> None:
            nonlocal active_heading
            for piece in _split_long_text(buf, chunk_size=chunk_size, chunk_overlap=chunk_overlap):
                detected = _detect_heading_in_block(piece)
                if detected:
                    active_heading = detected
                heading_for_chunk = heading_hint or active_heading
                idx = len(chunks)
                chunks.append(
                    DocumentChunkData(
                        chunk_index=idx,
                        content=piece,
                        page_number=page.page_number,
                        section_heading=heading_for_chunk,
                        token_count=max(1, len(piece.split())),
                        metadata={
                            "document_id": doc_id_str,
                            "title": title,
                            "original_filename": original_filename,
                            "page_number": page.page_number,
                            "chunk_index": idx,
                            "section_heading": heading_for_chunk,
                        },
                    )
                )

        for para in paragraphs:
            para_heading = _detect_heading_in_block(para)
            if para_heading and buffered:
                _flush_buffer(buffered, active_heading)
                buffered = para
                active_heading = para_heading
            elif not buffered:
                if para_heading:
                    active_heading = para_heading
                buffered = para
            elif len(buffered) + 2 + len(para) <= chunk_size:
                buffered = f"{buffered}\n\n{para}"
            else:
                _flush_buffer(buffered, active_heading)
                # Preserve tail overlap context across paragraph flush within the same page.
                if chunk_overlap > 0 and len(buffered) > chunk_overlap and (len(para) + chunk_overlap) <= chunk_size:
                    overlap_tail = buffered[-chunk_overlap:].lstrip()
                    buffered = f"{overlap_tail}\n\n{para}" if overlap_tail else para
                else:
                    buffered = para
                if para_heading:
                    active_heading = para_heading

        if buffered:
            _flush_buffer(buffered, active_heading)

    if not chunks:
        raise ExtractionError("Chunking produced zero non-empty chunks.")
    return chunks

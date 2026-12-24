from dataclasses import dataclass
import hashlib
import re
from typing import Any

# Counts are explicitly in Unicode characters (not tokens).
DEFAULT_CHUNK_SIZE_CHARS = 900
DEFAULT_CHUNK_OVERLAP_CHARS = 100
DEFAULT_CHUNKER_VERSION = "char-v1"

_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n+")
_HEADING_LINE_RE = re.compile(r"^(?:#{1,6}\s+.+|\d+(?:\.\d+)*\s+[A-Z].{0,80}|[A-Z][A-Z0-9\s\-:]{3,60})$")
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+")


class ChunkConfigError(ValueError):
    """Raised when chunker configuration is invalid."""


@dataclass(frozen=True)
class ChunkConfig:
    """Explicit character-based chunking configuration."""

    chunk_size_chars: int = DEFAULT_CHUNK_SIZE_CHARS
    chunk_overlap_chars: int = DEFAULT_CHUNK_OVERLAP_CHARS
    version: str = DEFAULT_CHUNKER_VERSION
    unit: str = "characters"

    def __post_init__(self) -> None:
        if self.unit != "characters":
            raise ChunkConfigError("Only unit='characters' is supported by this chunker.")
        if not isinstance(self.chunk_size_chars, int) or self.chunk_size_chars <= 0:
            raise ChunkConfigError("chunk_size_chars must be a positive integer.")
        if not isinstance(self.chunk_overlap_chars, int) or self.chunk_overlap_chars < 0:
            raise ChunkConfigError("chunk_overlap_chars must be a non-negative integer.")
        if self.chunk_overlap_chars >= self.chunk_size_chars:
            raise ChunkConfigError("chunk_overlap_chars must be strictly less than chunk_size_chars.")
        if not isinstance(self.version, str) or not self.version.strip():
            raise ChunkConfigError("version must be a non-empty string.")

    def config_signature(self) -> str:
        return f"{self.version}:chars:{self.chunk_size_chars}:overlap:{self.chunk_overlap_chars}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "unit": self.unit,
            "chunk_size_chars": self.chunk_size_chars,
            "chunk_overlap_chars": self.chunk_overlap_chars,
            "signature": self.config_signature(),
        }


@dataclass(frozen=True)
class Chunk:
    """Deterministic page-scoped chunk with 0-indexed half-open offsets [char_start, char_end)."""

    chunk_id: str
    document_id: str
    filename: str
    page_number: int
    chunk_index: int
    vector_position: int
    text: str
    char_start: int
    char_end: int
    chunker_config_version: str


def make_chunk_id(
    document_id: str,
    page_number: int,
    chunk_index: int,
    text: str,
    config: ChunkConfig,
) -> str:
    """Compute a deterministic SHA-256 chunk ID (never uses Python's randomized hash())."""
    payload = "\x1f".join(
        [
            document_id,
            str(page_number),
            str(chunk_index),
            config.config_signature(),
            text,
        ]
    ).encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()[:24]
    return f"chk_{digest}"


def _find_paragraph_spans(page_text: str) -> list[tuple[int, int]]:
    """Return trimmed non-empty (start, end) spans preserving original page offsets."""
    spans: list[tuple[int, int]] = []
    pos = 0
    for match in _PARAGRAPH_SPLIT_RE.finditer(page_text):
        seg_start, seg_end = pos, match.start()
        trimmed = _trim_span(page_text, seg_start, seg_end)
        if trimmed is not None:
            spans.append(trimmed)
        pos = match.end()
    trimmed = _trim_span(page_text, pos, len(page_text))
    if trimmed is not None:
        spans.append(trimmed)
    return spans


def _trim_span(text: str, start: int, end: int) -> tuple[int, int] | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if start >= end:
        return None
    return (start, end)


def _split_long_span(
    text: str,
    start: int,
    end: int,
    chunk_size: int,
    chunk_overlap: int,
) -> list[tuple[int, int]]:
    """Deterministically split an oversized span with guaranteed forward progress."""
    spans: list[tuple[int, int]] = []
    cursor = start

    while cursor < end:
        remaining = end - cursor
        if remaining <= chunk_size:
            trimmed = _trim_span(text, cursor, end)
            if trimmed is not None:
                spans.append(trimmed)
            break

        hard_end = cursor + chunk_size
        window = text[cursor:hard_end]

        # Prefer sentence boundary, then newline, then word boundary (only in back half).
        split_at = -1
        min_break = max(chunk_size // 2, 1)

        sent_matches = list(_SENTENCE_BOUNDARY_RE.finditer(window))
        for m in reversed(sent_matches):
            if m.start() >= min_break:
                split_at = cursor + m.start()
                break

        if split_at == -1:
            nl = window.rfind("\n", min_break)
            if nl != -1:
                split_at = cursor + nl

        if split_at == -1:
            sp = window.rfind(" ", min_break)
            if sp != -1:
                split_at = cursor + sp

        if split_at == -1 or split_at <= cursor:
            split_at = hard_end

        trimmed = _trim_span(text, cursor, split_at)
        if trimmed is not None:
            spans.append(trimmed)

        if split_at >= end:
            break

        # Advance strictly forward even with overlap.
        next_cursor = max(split_at - chunk_overlap, cursor + 1)
        # Snap overlap start forward to a clean word boundary if it lands mid-word.
        if next_cursor > cursor + 1 and next_cursor < split_at and not text[next_cursor].isspace():
            if not text[next_cursor - 1].isspace():
                ws = text.find(" ", next_cursor, split_at)
                if ws != -1 and ws + 1 < split_at:
                    next_cursor = ws + 1
        cursor = next_cursor

    return spans


def _is_heading(segment: str) -> bool:
    first_line = segment.splitlines()[0].strip() if segment else ""
    return len(segment) <= 100 and bool(_HEADING_LINE_RE.match(first_line))


def _chunk_page_spans(page_text: str, config: ChunkConfig) -> list[tuple[int, int]]:
    """Pack paragraph/heading spans into character-bounded chunks with overlap."""
    para_spans = _find_paragraph_spans(page_text)
    if not para_spans:
        return []

    chunk_size = config.chunk_size_chars
    overlap = config.chunk_overlap_chars

    raw_spans: list[tuple[int, int]] = []
    current_start: int | None = None
    current_end: int | None = None

    def flush() -> None:
        nonlocal current_start, current_end
        if current_start is not None and current_end is not None:
            trimmed = _trim_span(page_text, current_start, current_end)
            if trimmed is not None:
                raw_spans.append(trimmed)
        current_start = None
        current_end = None

    for p_start, p_end in para_spans:
        p_len = p_end - p_start
        p_text = page_text[p_start:p_end]

        if p_len > chunk_size:
            flush()
            raw_spans.extend(_split_long_span(page_text, p_start, p_end, chunk_size, overlap))
            continue

        if current_start is None:
            current_start = p_start
            current_end = p_end
            continue

        # Prefer starting a new chunk before a standalone heading when current chunk has substance.
        combined_len = p_end - current_start
        if _is_heading(p_text) and (current_end - current_start) >= max(chunk_size // 3, 1):
            flush()
            current_start = p_start
            current_end = p_end
            continue

        if combined_len <= chunk_size:
            current_end = p_end
        else:
            prev_start, prev_end = current_start, current_end
            flush()
            # Carry trailing overlap characters from previous chunk when possible without exceeding chunk_size.
            if overlap > 0 and (prev_end - prev_start) > 0:
                ov_start = max(prev_start, prev_end - overlap)
                # Snap forward to word boundary so overlap does not start mid-word.
                if ov_start > prev_start and not page_text[ov_start - 1].isspace():
                    ws = page_text.find(" ", ov_start, prev_end)
                    if ws != -1 and ws + 1 < prev_end:
                        ov_start = ws + 1
                if (p_end - ov_start) <= chunk_size:
                    current_start = ov_start
                    current_end = p_end
                    continue
            current_start = p_start
            current_end = p_end

    flush()
    return raw_spans


def chunk_pages(
    document_id: str,
    filename: str,
    pages: list[dict[str, Any]],
    config: ChunkConfig | None = None,
) -> list[Chunk]:
    """Chunk page records deterministically without ever crossing physical page boundaries.

    Each input page dict must provide:
      - page_number: 1-indexed int
      - extracted_text: str
    Offsets char_start and char_end are 0-indexed half-open slices into the original
    page's extracted_text: original_page_text[char_start:char_end] == chunk.text.
    """
    cfg = config if config is not None else ChunkConfig()
    if not document_id or not isinstance(document_id, str):
        raise ValueError("document_id must be a non-empty string.")

    # Sort deterministically by physical page number.
    ordered_pages = sorted(pages, key=lambda p: int(p["page_number"]))
    chunks: list[Chunk] = []
    vector_pos = 0

    for page in ordered_pages:
        page_number = int(page["page_number"])
        if page_number < 1:
            raise ValueError("page_number must be 1-indexed (>= 1).")
        page_text = page.get("extracted_text") or ""
        if not page_text.strip():
            continue

        spans = _chunk_page_spans(page_text, cfg)
        for chunk_index, (char_start, char_end) in enumerate(spans):
            chunk_text = page_text[char_start:char_end]
            if not chunk_text.strip():
                continue
            cid = make_chunk_id(document_id, page_number, chunk_index, chunk_text, cfg)
            chunks.append(
                Chunk(
                    chunk_id=cid,
                    document_id=document_id,
                    filename=filename,
                    page_number=page_number,
                    chunk_index=chunk_index,
                    vector_position=vector_pos,
                    text=chunk_text,
                    char_start=char_start,
                    char_end=char_end,
                    chunker_config_version=cfg.config_signature(),
                )
            )
            vector_pos += 1

    return chunks

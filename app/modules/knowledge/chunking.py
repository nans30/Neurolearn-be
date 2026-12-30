import re
from dataclasses import dataclass
from typing import Any

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


@dataclass(slots=True)
class TextChunkDraft:
    chunk_index: int
    page_number: int | None
    section_title: str | None
    content: str
    token_estimate: int


def _estimate_tokens(text: str) -> int:
    # Practical approximation: ~1.3 tokens per word
    words = len(text.split())
    return max(1, int(words * 1.3))


def _split_long_block(block: str, max_chars: int, overlap_chars: int) -> list[str]:
    if len(block) <= max_chars:
        return [block]

    sentences = SENTENCE_SPLIT_RE.split(block)
    pieces: list[str] = []
    current = ""

    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) > max_chars:
            if current:
                pieces.append(current.strip())
                current = ""
            start = 0
            step = max(100, max_chars - overlap_chars)
            while start < len(sentence):
                pieces.append(sentence[start : start + max_chars].strip())
                start += step
            continue

        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                pieces.append(current.strip())
            tail = current[-overlap_chars:].strip() if overlap_chars > 0 and current else ""
            current = f"{tail} {sentence}".strip() if tail else sentence

    if current.strip():
        pieces.append(current.strip())
    return pieces


def chunk_sections(
    sections: list[dict[str, Any]],
    *,
    fallback_text: str | None = None,
    chunk_size: int = 900,
    chunk_overlap: int = 150,
) -> list[TextChunkDraft]:
    """Split extracted document sections into semantic-boundary chunks with citation metadata."""
    normalized_sections = sections or (
        [{"page_number": 1, "section_title": "Document", "text": fallback_text or ""}]
        if fallback_text
        else []
    )

    drafts: list[TextChunkDraft] = []
    chunk_idx = 0

    for sec in normalized_sections:
        raw_text = str(sec.get("text") or "").strip()
        if not raw_text:
            continue
        page_number = sec.get("page_number")
        section_title = sec.get("section_title")

        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", raw_text) if p.strip()]
        buffer = ""

        for para in paragraphs:
            if len(para) > chunk_size:
                if buffer:
                    drafts.append(
                        TextChunkDraft(
                            chunk_index=chunk_idx,
                            page_number=page_number,
                            section_title=section_title,
                            content=buffer,
                            token_estimate=_estimate_tokens(buffer),
                        )
                    )
                    chunk_idx += 1
                    buffer = ""

                for piece in _split_long_block(para, chunk_size, chunk_overlap):
                    drafts.append(
                        TextChunkDraft(
                            chunk_index=chunk_idx,
                            page_number=page_number,
                            section_title=section_title,
                            content=piece,
                            token_estimate=_estimate_tokens(piece),
                        )
                    )
                    chunk_idx += 1
                continue

            candidate = f"{buffer}\n\n{para}".strip() if buffer else para
            if len(candidate) <= chunk_size:
                buffer = candidate
            else:
                if buffer:
                    drafts.append(
                        TextChunkDraft(
                            chunk_index=chunk_idx,
                            page_number=page_number,
                            section_title=section_title,
                            content=buffer,
                            token_estimate=_estimate_tokens(buffer),
                        )
                    )
                    chunk_idx += 1
                tail = buffer[-chunk_overlap:].strip() if chunk_overlap > 0 and buffer else ""
                buffer = f"{tail}\n\n{para}".strip() if tail else para

        if buffer:
            drafts.append(
                TextChunkDraft(
                    chunk_index=chunk_idx,
                    page_number=page_number,
                    section_title=section_title,
                    content=buffer,
                    token_estimate=_estimate_tokens(buffer),
                )
            )
            chunk_idx += 1

    return drafts

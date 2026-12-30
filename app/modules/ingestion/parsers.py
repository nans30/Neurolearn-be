import re
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from docx import Document as DocxDocument
from openpyxl import load_workbook
from PIL import Image
from pptx import Presentation
from pypdf import PdfReader


@dataclass(slots=True)
class ExtractedSection:
    page_number: int | None
    section_title: str | None
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_number": self.page_number,
            "section_title": self.section_title,
            "text": self.text,
        }


@dataclass(slots=True)
class ExtractionResult:
    full_text: str
    sections: list[ExtractedSection]
    page_count: int | None
    word_count: int
    char_count: int
    metadata: dict[str, Any]


def normalize_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _finalize(
    sections: list[ExtractedSection],
    *,
    page_count: int | None,
    metadata: dict[str, Any] | None = None,
) -> ExtractionResult:
    cleaned_sections: list[ExtractedSection] = []
    for sec in sections:
        norm = normalize_text(sec.text)
        if norm:
            cleaned_sections.append(
                ExtractedSection(
                    page_number=sec.page_number,
                    section_title=sec.section_title,
                    text=norm,
                )
            )

    full_text = "\n\n".join(sec.text for sec in cleaned_sections).strip()
    words = len(full_text.split()) if full_text else 0
    return ExtractionResult(
        full_text=full_text,
        sections=cleaned_sections,
        page_count=page_count,
        word_count=words,
        char_count=len(full_text),
        metadata=metadata or {},
    )


def parse_pdf(data: bytes) -> ExtractionResult:
    reader = PdfReader(BytesIO(data))
    sections: list[ExtractedSection] = []
    for idx, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        sections.append(
            ExtractedSection(
                page_number=idx,
                section_title=f"Page {idx}",
                text=text,
            )
        )
    result = _finalize(sections, page_count=len(reader.pages))
    if not result.full_text:
        raise ValueError(
            "PDF contains no selectable text (possibly scanned). "
            "Configure an OCR provider to extract text from scanned PDFs."
        )
    return result


def parse_docx(data: bytes) -> ExtractionResult:
    doc = DocxDocument(BytesIO(data))
    sections: list[ExtractedSection] = []
    current_title = "Document"
    buffer: list[str] = []

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style_name = (para.style.name or "").lower() if para.style else ""
        if style_name.startswith("heading"):
            if buffer:
                sections.append(
                    ExtractedSection(
                        page_number=None,
                        section_title=current_title,
                        text="\n".join(buffer),
                    )
                )
                buffer = []
            current_title = text[:160]
        else:
            buffer.append(text)

    for table_idx, table in enumerate(doc.tables, start=1):
        rows_text: list[str] = []
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                rows_text.append(" | ".join(cells))
        if rows_text:
            sections.append(
                ExtractedSection(
                    page_number=None,
                    section_title=f"Table {table_idx}",
                    text="\n".join(rows_text),
                )
            )

    if buffer:
        sections.append(
            ExtractedSection(
                page_number=None,
                section_title=current_title,
                text="\n".join(buffer),
            )
        )
    return _finalize(sections, page_count=None)


def parse_pptx(data: bytes) -> ExtractionResult:
    prs = Presentation(BytesIO(data))
    sections: list[ExtractedSection] = []
    for idx, slide in enumerate(prs.slides, start=1):
        slide_title: str | None = None
        parts: list[str] = []
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            text = shape.text_frame.text.strip()
            if not text:
                continue
            if slide_title is None and shape == slide.shapes.title:
                slide_title = text[:160]
            parts.append(text)
        sections.append(
            ExtractedSection(
                page_number=idx,
                section_title=slide_title or f"Slide {idx}",
                text="\n".join(parts),
            )
        )
    return _finalize(sections, page_count=len(prs.slides))


def parse_xlsx(data: bytes) -> ExtractionResult:
    wb = load_workbook(BytesIO(data), data_only=True, read_only=True)
    sections: list[ExtractedSection] = []
    try:
        for idx, sheet in enumerate(wb.worksheets, start=1):
            lines: list[str] = []
            for row in sheet.iter_rows(values_only=True):
                cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
                if cells:
                    lines.append(" | ".join(cells))
            sections.append(
                ExtractedSection(
                    page_number=idx,
                    section_title=f"Sheet: {sheet.title}",
                    text="\n".join(lines),
                )
            )
    finally:
        wb.close()
    return _finalize(sections, page_count=len(sections))


def parse_plain_text(data: bytes, *, section_title: str = "Content") -> ExtractionResult:
    try:
        decoded = data.decode("utf-8")
    except UnicodeDecodeError:
        decoded = data.decode("latin-1", errors="replace")
    return _finalize(
        [ExtractedSection(page_number=1, section_title=section_title, text=decoded)],
        page_count=1,
    )


def parse_image_with_optional_ocr(data: bytes) -> ExtractionResult:
    with Image.open(BytesIO(data)) as img:
        width, height = img.size
        img_format = img.format

    try:
        import pytesseract  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ValueError(
            f"Image validated ({img_format} {width}x{height}), but no OCR engine is configured. "
            "Install Tesseract/pytesseract or configure an OCR provider to extract text."
        ) from exc

    with Image.open(BytesIO(data)) as img:
        text = str(pytesseract.image_to_string(img))
    return _finalize(
        [ExtractedSection(page_number=1, section_title="Image OCR", text=text)],
        page_count=1,
        metadata={"width": width, "height": height, "format": img_format},
    )


def extract_document_content(
    *,
    source_type: str,
    extension: str | None,
    data: bytes | None,
    source_url: str | None = None,
) -> ExtractionResult:
    if source_type == "youtube_url":
        raise ValueError(
            f"YouTube URL stored ({source_url}), but no transcript/STT provider is configured yet. "
            "Configure a transcription provider to complete YouTube ingestion."
        )

    if data is None:
        raise ValueError("No document payload available for extraction.")

    if source_type == "manual_text":
        return parse_plain_text(data, section_title="Manual Note")

    ext = (extension or "").lower()
    if ext == "pdf":
        return parse_pdf(data)
    if ext == "docx":
        return parse_docx(data)
    if ext == "pptx":
        return parse_pptx(data)
    if ext == "xlsx":
        return parse_xlsx(data)
    if ext in {"txt", "md"}:
        return parse_plain_text(data)
    if ext in {"jpg", "jpeg", "png", "webp"}:
        return parse_image_with_optional_ocr(data)
    if ext in {"mp3", "wav", "m4a", "mp4", "mov"}:
        raise ValueError(
            f"Media file (.{ext}) stored safely, but no Speech-to-Text provider is configured. "
            "Configure an STT provider (e.g. OpenAI Whisper) to transcribe audio/video."
        )

    raise ValueError(f"Unsupported extension for extraction: .{ext}")

import re
from dataclasses import dataclass
from pathlib import Path

from fastapi import status

from app.core.exceptions import AppError

ALLOWED_EXTENSIONS: dict[str, set[str]] = {
    "pdf": {"application/pdf"},
    "docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
        "application/zip",
    },
    "pptx": {
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/octet-stream",
        "application/zip",
    },
    "xlsx": {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/octet-stream",
        "application/zip",
    },
    "txt": {"text/plain", "application/octet-stream"},
    "md": {"text/markdown", "text/plain", "application/octet-stream"},
    "jpg": {"image/jpeg"},
    "jpeg": {"image/jpeg"},
    "png": {"image/png"},
    "webp": {"image/webp"},
    "mp3": {"audio/mpeg", "audio/mp3"},
    "wav": {"audio/wav", "audio/x-wav", "audio/wave"},
    "m4a": {"audio/mp4", "audio/x-m4a", "audio/m4a"},
    "mp4": {"video/mp4"},
    "mov": {"video/quicktime"},
}

YOUTUBE_URL_PATTERN = re.compile(
    r"^https?://(www\.|m\.)?(youtube\.com/(watch\?v=|shorts/|embed/)|youtu\.be/)[A-Za-z0-9_-]{6,}",
    re.IGNORECASE,
)


@dataclass(slots=True)
class ValidatedUpload:
    filename: str
    extension: str
    mime_type: str
    size_bytes: int


def _validate_magic_bytes(extension: str, data: bytes) -> None:
    if not data:
        raise AppError(
            code="EMPTY_FILE",
            message="Uploaded file is empty.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if extension == "pdf" and not data.startswith(b"%PDF-"):
        raise AppError(
            code="INVALID_FILE_SIGNATURE",
            message="File content does not match PDF signature.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if extension in {"docx", "pptx", "xlsx"} and not data.startswith(b"PK\x03\x04"):
        raise AppError(
            code="INVALID_FILE_SIGNATURE",
            message=f"File content does not match {extension.upper()} archive signature.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if extension == "png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise AppError(
            code="INVALID_FILE_SIGNATURE",
            message="File content does not match PNG signature.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if extension in {"jpg", "jpeg"} and not data.startswith(b"\xff\xd8\xff"):
        raise AppError(
            code="INVALID_FILE_SIGNATURE",
            message="File content does not match JPEG signature.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if extension == "webp" and not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        raise AppError(
            code="INVALID_FILE_SIGNATURE",
            message="File content does not match WEBP signature.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )


def validate_uploaded_file(
    *,
    filename: str | None,
    content_type: str | None,
    data: bytes,
    max_size_mb: int,
) -> ValidatedUpload:
    if not filename or not filename.strip():
        raise AppError(
            code="INVALID_FILENAME",
            message="Uploaded file must have a filename.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    safe_name = Path(filename).name.strip()
    ext = Path(safe_name).suffix.lower().lstrip(".")
    if ext not in ALLOWED_EXTENSIONS:
        raise AppError(
            code="UNSUPPORTED_FILE_TYPE",
            message=f"Unsupported file type '.{ext or 'unknown'}'.",
            status_code=status.HTTP_400_BAD_REQUEST,
            details={"supported_extensions": sorted(ALLOWED_EXTENSIONS.keys())},
        )

    size_bytes = len(data)
    max_bytes = max_size_mb * 1024 * 1024
    if size_bytes > max_bytes:
        raise AppError(
            code="FILE_TOO_LARGE",
            message=f"File exceeds the maximum allowed size of {max_size_mb} MB.",
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        )

    mime = (content_type or "application/octet-stream").split(";")[0].strip().lower()
    if mime not in ALLOWED_EXTENSIONS[ext] and mime != "application/octet-stream":
        raise AppError(
            code="INVALID_MIME_TYPE",
            message=f"MIME type '{mime}' does not match extension '.{ext}'.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    _validate_magic_bytes(ext, data)
    return ValidatedUpload(
        filename=safe_name,
        extension=ext,
        mime_type=mime,
        size_bytes=size_bytes,
    )


def validate_youtube_url(url: str) -> str:
    cleaned = url.strip()
    if not YOUTUBE_URL_PATTERN.match(cleaned):
        raise AppError(
            code="INVALID_YOUTUBE_URL",
            message="Please provide a valid YouTube video URL.",
            status_code=status.HTTP_400_BAD_REQUEST,
        )
    return cleaned

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DocumentSourceType = Literal["file", "manual_text", "youtube_url"]
DocumentStatus = Literal["uploaded", "queued", "processing", "completed", "failed"]


class ManualTextIngestRequest(BaseModel):
    title: str = Field(min_length=2, max_length=255)
    content: str = Field(min_length=10, max_length=500_000)


class UrlIngestRequest(BaseModel):
    url: str = Field(min_length=10, max_length=1000)
    title: str | None = Field(default=None, min_length=2, max_length=255)


class BackgroundJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    job_type: str
    celery_task_id: str | None = None
    status: str
    progress_percent: int
    attempts: int
    max_attempts: int
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime


class DocumentSectionPreview(BaseModel):
    page_number: int | None = None
    section_title: str | None = None
    text: str


class DocumentVersionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version_number: int
    word_count: int
    char_count: int
    created_at: datetime


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    uploaded_by: uuid.UUID | None = None
    title: str
    original_filename: str | None = None
    source_type: DocumentSourceType | str
    mime_type: str
    file_extension: str | None = None
    file_size_bytes: int
    source_url: str | None = None
    status: DocumentStatus | str
    progress_percent: int
    error_message: str | None = None
    page_count: int | None = None
    word_count: int
    current_version: int
    doc_metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class DocumentDetailResponse(DocumentResponse):
    extracted_text_preview: str | None = None
    sections_count: int = 0
    latest_version: DocumentVersionSummary | None = None
    recent_jobs: list[BackgroundJobResponse] = Field(default_factory=list)


class BatchUploadResponse(BaseModel):
    documents: list[DocumentResponse]
    skipped_duplicates: list[str] = Field(default_factory=list)

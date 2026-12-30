import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class NoteCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content_markdown: str = Field(default="", max_length=50000)
    tags: list[str] = Field(default_factory=list, max_length=15)
    linked_concept_ids: list[str] = Field(default_factory=list, max_length=20)
    is_pinned: bool = False


class NoteUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content_markdown: str | None = Field(default=None, max_length=50000)
    tags: list[str] | None = Field(default=None, max_length=15)
    linked_concept_ids: list[str] | None = Field(default=None, max_length=20)
    is_pinned: bool | None = None


class NoteResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    author_id: uuid.UUID | None
    title: str
    content_markdown: str
    tags: list[str]
    linked_concept_ids: list[str]
    is_pinned: bool
    created_at: datetime
    updated_at: datetime

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MaterialType = Literal[
    "summary",
    "detailed_notes",
    "study_guide",
    "flashcards",
    "quiz",
    "key_concepts",
    "terminology",
    "practice_questions",
]


class GenerationCreateRequest(BaseModel):
    material_type: MaterialType
    title: str | None = Field(default=None, min_length=2, max_length=255)
    focus_topic: str | None = Field(default=None, max_length=500)
    document_ids: list[uuid.UUID] | None = None
    item_count: int = Field(default=6, ge=2, le=20)


class LearningMaterialUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=255)
    content_markdown: str | None = Field(default=None, min_length=1, max_length=200_000)
    structured_data: dict[str, Any] | None = None


class LearningMaterialResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    generation_id: uuid.UUID | None = None
    created_by: uuid.UUID | None = None
    material_type: MaterialType | str
    title: str
    content_markdown: str
    structured_data: dict[str, Any]
    source_document_ids: list[str]
    citations: list[dict[str, Any]]
    knowledge_context_version: int
    created_at: datetime
    updated_at: datetime

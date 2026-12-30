import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

FSRSRating = Literal[1, 2, 3, 4]


class DeckCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    auto_generate: bool = False
    card_count: int = Field(default=6, ge=1, le=20)


class CardCreateRequest(BaseModel):
    front: str = Field(min_length=2, max_length=2000)
    back: str = Field(min_length=2, max_length=4000)
    hint: str | None = Field(default=None, max_length=500)
    concept_id: uuid.UUID | None = None


class CardReviewRequest(BaseModel):
    rating: FSRSRating


class FlashcardResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    deck_id: uuid.UUID
    workspace_id: uuid.UUID
    concept_id: uuid.UUID | None = None
    front: str
    back: str
    hint: str | None = None
    source_citation: dict[str, Any]
    stability: float
    difficulty: float
    elapsed_days: float
    scheduled_days: int
    reps: int
    lapses: int
    state: str
    due_at: datetime
    last_reviewed_at: datetime | None = None


class DeckSummaryResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    description: str | None = None
    total_cards: int
    due_cards: int
    created_at: datetime
    updated_at: datetime


class DeckDetailResponse(DeckSummaryResponse):
    cards: list[FlashcardResponse] = Field(default_factory=list)


class CardReviewResponse(BaseModel):
    card: FlashcardResponse
    review_id: uuid.UUID
    rating: int
    scheduled_days: int
    retrievability: float
    mastery_updated: bool = False

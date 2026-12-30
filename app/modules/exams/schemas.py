import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ExamBlueprintCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    duration_minutes: int = Field(default=30, ge=5, le=240)
    passing_score: float = Field(default=70.0, ge=10.0, le=100.0)
    question_count: int = Field(default=5, ge=1, le=50)
    topic_weights: dict[str, float] = Field(default_factory=dict)
    difficulty_distribution: dict[str, float] = Field(
        default_factory=lambda: {"easy": 0.3, "medium": 0.5, "hard": 0.2}
    )


class ExamBlueprintResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    description: str | None
    duration_minutes: int
    passing_score: float
    question_count: int
    topic_weights: dict[str, float]
    difficulty_distribution: dict[str, float]
    created_at: datetime


class ExamQuestionPublic(BaseModel):
    id: uuid.UUID
    order_index: int
    question_type: str
    prompt: str
    options: list[str]
    points: float
    concept_id: uuid.UUID | None


class ExamSessionStartResponse(BaseModel):
    session_id: uuid.UUID
    blueprint_id: uuid.UUID
    workspace_id: uuid.UUID
    quiz_id: uuid.UUID
    title: str
    status: str
    duration_minutes: int
    passing_score: float
    started_at: datetime
    expires_at: datetime
    questions: list[ExamQuestionPublic]


class ExamAnswerInput(BaseModel):
    question_id: uuid.UUID
    submitted_answer: Any


class ExamSubmitRequest(BaseModel):
    answers: list[ExamAnswerInput] = Field(default_factory=list)
    time_spent_seconds: int = Field(default=0, ge=0, le=86400)


class ExamTopicBreakdownItem(BaseModel):
    topic: str
    correct: int
    total: int
    accuracy_pct: float


class ExamResultResponse(BaseModel):
    id: uuid.UUID
    exam_session_id: uuid.UUID
    workspace_id: uuid.UUID
    score_earned: float
    score_possible: float
    percentage: float
    passed: bool
    readiness_score: float
    topic_breakdown: list[ExamTopicBreakdownItem]
    weak_concepts: list[str]
    recommendations: list[str]
    created_at: datetime


class ExamSessionSummaryResponse(BaseModel):
    id: uuid.UUID
    blueprint_id: uuid.UUID
    blueprint_title: str
    status: str
    started_at: datetime
    expires_at: datetime
    submitted_at: datetime | None
    time_spent_seconds: int
    percentage: float | None
    passed: bool | None
    readiness_score: float | None

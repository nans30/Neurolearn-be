import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

QuestionType = Literal[
    "multiple_choice",
    "multiple_select",
    "true_false",
    "fill_blank",
    "short_answer",
    "essay",
]


class QuestionCreateItem(BaseModel):
    question_type: QuestionType = "multiple_choice"
    prompt: str = Field(min_length=5, max_length=2000)
    options: list[str] = Field(default_factory=list)
    correct_answer: Any
    rubric: str | None = Field(default=None, max_length=1000)
    explanation: str | None = Field(default=None, max_length=2000)
    concept_id: uuid.UUID | None = None
    points: float = Field(default=1.0, ge=0.5, le=20.0)
    difficulty: float = Field(default=0.5, ge=0.1, le=1.0)


class QuizCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    time_limit_minutes: int | None = Field(default=None, ge=1, le=240)
    auto_generate: bool = False
    question_count: int = Field(default=5, ge=1, le=20)
    questions: list[QuestionCreateItem] = Field(default_factory=list)


class QuestionPublicResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_index: int
    question_type: str
    prompt: str
    options: list[str]
    concept_id: uuid.UUID | None = None
    points: float
    difficulty: float
    source_citation: dict[str, Any]


class QuizSummaryResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    description: str | None = None
    time_limit_minutes: int | None = None
    question_count: int
    knowledge_context_version: int
    created_at: datetime


class QuizDetailResponse(QuizSummaryResponse):
    questions: list[QuestionPublicResponse] = Field(default_factory=list)


class AttemptAnswerInput(BaseModel):
    question_id: uuid.UUID
    answer: Any


class AttemptSubmitRequest(BaseModel):
    answers: list[AttemptAnswerInput]
    time_spent_seconds: int = Field(default=0, ge=0, le=86400)


class GradedAnswerResponse(BaseModel):
    question_id: uuid.UUID
    prompt: str
    question_type: str
    submitted_answer: Any
    correct_answer: Any
    is_correct: bool
    points_earned: float
    points_possible: float
    feedback: str | None = None
    explanation: str | None = None
    grading_method: str
    concept_id: uuid.UUID | None = None
    source_citation: dict[str, Any]


class AttemptStartResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    quiz_id: uuid.UUID
    workspace_id: uuid.UUID
    status: str
    started_at: datetime


class AttemptResultResponse(BaseModel):
    id: uuid.UUID
    quiz_id: uuid.UUID
    workspace_id: uuid.UUID
    status: str
    started_at: datetime
    submitted_at: datetime | None = None
    score_earned: float
    score_possible: float
    percentage: float
    time_spent_seconds: int
    mastery_updates: int = 0
    answers: list[GradedAnswerResponse] = Field(default_factory=list)

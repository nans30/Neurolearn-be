import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

RecommendationStatus = Literal["completed", "dismissed"]


class LearningGapResponse(BaseModel):
    id: uuid.UUID
    concept_id: uuid.UUID
    concept_name: str
    severity: str
    current_mastery: float
    retention_estimate: float
    reason: str
    status: str
    detected_at: datetime


class LearningRecommendationResponse(BaseModel):
    id: uuid.UUID
    concept_id: uuid.UUID | None = None
    concept_name: str | None = None
    action_type: str
    priority_score: float
    title: str
    rationale: str
    estimated_minutes: int
    status: str
    created_at: datetime


class LearningPathStepResponse(BaseModel):
    step_number: int
    concept_id: uuid.UUID
    concept_name: str
    current_mastery: float
    retention_estimate: float
    importance_score: float
    recommended_action: str
    reason: str
    prerequisite_names: list[str] = Field(default_factory=list)


class AdaptiveDashboardResponse(BaseModel):
    average_mastery: float
    average_retention: float
    tracked_concepts: int
    total_workspace_concepts: int
    open_gaps_count: int
    gaps: list[LearningGapResponse]
    recommendations: list[LearningRecommendationResponse]
    learning_path: list[LearningPathStepResponse]
    recent_history: list[dict[str, object]]


class RecommendationStatusUpdateRequest(BaseModel):
    status: RecommendationStatus

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

GoalPriority = Literal["high", "medium", "low"]


class StudyGoalCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    target_date: date | None = None
    priority: GoalPriority = "medium"
    target_mastery: float = Field(default=80.0, ge=40.0, le=100.0)


class StudyGoalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    description: str | None = None
    target_date: date | None = None
    priority: str
    target_mastery: float
    status: str
    created_at: datetime


class AvailabilitySlotInput(BaseModel):
    weekday: int = Field(ge=0, le=6)
    available_minutes: int = Field(ge=0, le=480)
    preferred_start_hour: int = Field(default=19, ge=0, le=23)
    is_active: bool = True


class AvailabilityUpdateRequest(BaseModel):
    slots: list[AvailabilitySlotInput] = Field(min_length=1, max_length=7)


class AvailabilitySlotResponse(BaseModel):
    weekday: int
    available_minutes: int
    preferred_start_hour: int
    is_active: bool


class StudyTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    goal_id: uuid.UUID | None = None
    concept_id: uuid.UUID | None = None
    title: str
    task_type: str
    scheduled_date: date
    estimated_minutes: int
    priority_score: float
    status: str
    completed_at: datetime | None = None
    notes: str | None = None


class ScheduleGenerateRequest(BaseModel):
    days: int = Field(default=7, ge=1, le=21)


class ScheduleGenerateResponse(BaseModel):
    tasks_created: int
    total_scheduled_minutes: int
    start_date: date
    end_date: date
    tasks: list[StudyTaskResponse]


class RescheduleResponse(BaseModel):
    rescheduled_count: int
    tasks: list[StudyTaskResponse]


class TaskCompleteRequest(BaseModel):
    actual_minutes: int | None = Field(default=None, ge=1, le=480)

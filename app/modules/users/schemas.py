import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

LearningStyle = Literal["visual", "conceptual", "practice_heavy", "balanced", "socratic"]


class ProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    display_name: str | None = None
    avatar_url: str | None = None
    bio: str | None = None
    timezone: str
    preferred_language: str
    learning_style: str
    daily_study_minutes: int
    learning_preferences: dict[str, Any]
    settings: dict[str, Any]
    updated_at: datetime


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str
    role: str
    is_active: bool
    is_verified: bool
    last_login_at: datetime | None = None
    created_at: datetime


class UserWithProfileResponse(UserResponse):
    profile: ProfileResponse | None = None


class ProfileUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    display_name: str | None = Field(default=None, max_length=120)
    avatar_url: str | None = Field(default=None, max_length=500)
    bio: str | None = Field(default=None, max_length=1000)
    timezone: str | None = Field(default=None, min_length=2, max_length=64)
    preferred_language: str | None = Field(default=None, min_length=2, max_length=16)
    learning_style: LearningStyle | None = None
    daily_study_minutes: int | None = Field(default=None, ge=10, le=720)
    learning_preferences: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None

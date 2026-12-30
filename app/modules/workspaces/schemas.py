import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

WorkspaceCategory = Literal[
    "general",
    "computer_science",
    "mathematics",
    "science",
    "medicine",
    "engineering",
    "business",
    "language",
    "exam_prep",
    "research",
]
WorkspaceColor = Literal["slate", "blue", "emerald", "amber", "rose", "indigo", "teal"]
WorkspaceRole = Literal["owner", "editor", "viewer"]
AssignableWorkspaceRole = Literal["editor", "viewer"]


class WorkspaceCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    category: WorkspaceCategory = "general"
    color: WorkspaceColor = "slate"
    settings: dict[str, Any] = Field(default_factory=dict)


class WorkspaceUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    category: WorkspaceCategory | None = None
    color: WorkspaceColor | None = None
    settings: dict[str, Any] | None = None
    is_archived: bool | None = None


class WorkspaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    name: str
    slug: str
    description: str | None = None
    category: str
    color: str
    settings: dict[str, Any]
    is_archived: bool
    current_user_role: WorkspaceRole
    member_count: int = 1
    created_at: datetime
    updated_at: datetime


class WorkspaceMemberAddRequest(BaseModel):
    email: EmailStr
    role: AssignableWorkspaceRole = "viewer"


class WorkspaceMemberUpdateRequest(BaseModel):
    role: AssignableWorkspaceRole


class WorkspaceMemberResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID
    email: EmailStr
    full_name: str
    role: WorkspaceRole
    joined_at: datetime


class WorkspaceActivityResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    actor_id: uuid.UUID | None = None
    actor_name: str | None = None
    action: str
    summary: str
    details: dict[str, Any]
    created_at: datetime

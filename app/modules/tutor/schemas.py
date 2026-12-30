import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

TutorMode = Literal["standard", "step_by_step", "eli5", "socratic", "compare"]


class ConversationCreateRequest(BaseModel):
    title: str = Field(default="New Study Session", min_length=1, max_length=200)
    tutor_mode: TutorMode = "standard"
    custom_instructions: str | None = Field(default=None, max_length=2000)


class MessageSendRequest(BaseModel):
    content: str = Field(min_length=2, max_length=4000)
    tutor_mode: TutorMode | None = None
    document_ids: list[uuid.UUID] | None = None
    top_k: int = Field(default=5, ge=1, le=12)


class TutorMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    role: str
    content: str
    citations: list[dict[str, Any]]
    retrieved_chunk_ids: list[str]
    model_used: str | None = None
    prompt_tokens: int
    completion_tokens: int
    created_at: datetime


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID
    title: str
    tutor_mode: str
    custom_instructions: str | None = None
    knowledge_context_version: int
    last_message_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ConversationDetailResponse(ConversationResponse):
    messages: list[TutorMessageResponse] = Field(default_factory=list)


class TutorTurnResponse(BaseModel):
    user_message: TutorMessageResponse
    assistant_message: TutorMessageResponse
    knowledge_context_version: int

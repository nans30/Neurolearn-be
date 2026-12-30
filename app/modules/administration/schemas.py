import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

EvalType = Literal["rag_groundedness", "tutor_citation_rate", "mastery_coverage"]


class EvaluationRunCreateRequest(BaseModel):
    eval_type: EvalType = "rag_groundedness"
    notes: str | None = Field(default=None, max_length=1000)


class EvaluationRunResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    triggered_by: uuid.UUID | None
    eval_type: str
    status: str
    sample_count: int
    metrics: dict[str, Any]
    notes: str | None
    created_at: datetime


class AuditLogResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID | None
    actor_user_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: str | None
    metadata_json: dict[str, Any]
    ip_address: str | None
    created_at: datetime


class ProviderConfigSummary(BaseModel):
    llm_provider: str
    llm_model: str
    embedding_provider: str
    embedding_model: str
    stt_provider: str
    tts_provider: str
    storage_provider: str
    sandbox_provider: str
    openai_configured: bool
    gemini_configured: bool
    anthropic_configured: bool


class BackgroundJobSummary(BaseModel):
    id: uuid.UUID
    job_type: str
    status: str
    attempts: int
    error_message: str | None
    created_at: datetime


class AdminWorkspaceOverviewResponse(BaseModel):
    providers: ProviderConfigSummary
    total_ai_calls: int
    total_prompt_tokens: int
    total_completion_tokens: int
    estimated_cost_usd: float
    background_jobs: list[BackgroundJobSummary]
    recent_evaluations: list[EvaluationRunResponse]
    recent_audit_logs: list[AuditLogResponse]

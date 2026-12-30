import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

# --- AI Interactive Board ---


class BoardNode(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    label: str = Field(..., min_length=1, max_length=160)
    node_type: Literal["concept", "sticky", "question", "source"] = "concept"
    x: float = 0.0
    y: float = 0.0
    notes: str | None = Field(default=None, max_length=1000)


class BoardEdge(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    source: str
    target: str
    label: str = Field(default="related", max_length=64)


class StudyBoardCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    nodes: list[BoardNode] = Field(default_factory=list)
    edges: list[BoardEdge] = Field(default_factory=list)


class StudyBoardUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    nodes: list[BoardNode] | None = None
    edges: list[BoardEdge] | None = None


class StudyBoardResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime


# --- AI Debate & Critical Thinking ---


class DebateCreateRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=200)
    proposition: str = Field(..., min_length=5, max_length=1000)
    user_stance: Literal["for", "against"] = "for"


class DebateTurnInput(BaseModel):
    argument: str = Field(..., min_length=5, max_length=4000)


class DebateTurnResponse(BaseModel):
    id: uuid.UUID
    turn_index: int
    speaker: str
    content: str
    citations: list[dict[str, Any]]
    critique_notes: str | None
    created_at: datetime


class DebateSessionResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    topic: str
    proposition: str
    user_stance: str
    status: str
    rubric_scores: dict[str, Any]
    summary_feedback: str | None
    turns: list[DebateTurnResponse]
    created_at: datetime


# --- AI Voice Tutor & Podcast ---


class VoiceTutorTurnRequest(BaseModel):
    transcript: str = Field(..., min_length=2, max_length=2000)
    title: str | None = Field(default=None, max_length=200)


class PodcastCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    focus_topic: str | None = Field(default=None, max_length=200)
    target_minutes: int = Field(default=3, ge=1, le=15)


class AudioSegment(BaseModel):
    speaker: str
    text: str
    start_sec: int
    duration_sec: int


class SpeechCapabilityResponse(BaseModel):
    stt_provider: str
    tts_provider: str
    server_audio_enabled: bool
    browser_web_speech_recommended: bool
    note: str


class AudioSessionResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    mode: str
    title: str
    source_document_ids: list[str]
    transcript_segments: list[AudioSegment]
    citations: list[dict[str, Any]]
    duration_seconds: int
    speech_provider: str
    speech_capability: SpeechCapabilityResponse
    created_at: datetime


# --- Interactive Coding Lab ---


class CodingTestCase(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    function: str = Field(default="solve", min_length=1, max_length=64)
    args: list[Any] = Field(default_factory=list)
    expected: Any


class CodingChallengeCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    prompt: str = Field(..., min_length=10, max_length=5000)
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    starter_code: str = Field(..., min_length=5, max_length=8000)
    test_cases: list[CodingTestCase] = Field(..., min_length=1, max_length=20)
    concept_id: uuid.UUID | None = None


class CodingChallengeGenerateRequest(BaseModel):
    topic: str | None = Field(default=None, max_length=120)
    difficulty: Literal["easy", "medium", "hard"] = "medium"


class CodingChallengeResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    concept_id: uuid.UUID | None
    title: str
    prompt: str
    language: str
    difficulty: str
    starter_code: str
    test_cases: list[dict[str, Any]]
    created_at: datetime


class CodingSubmissionCreateRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=32768)


class CodingSubmissionResponse(BaseModel):
    id: uuid.UUID
    challenge_id: uuid.UUID
    workspace_id: uuid.UUID
    status: str
    passed_tests: int
    total_tests: int
    stdout: str
    stderr: str
    test_results: list[dict[str, Any]]
    execution_ms: int
    sandbox_provider: str
    created_at: datetime

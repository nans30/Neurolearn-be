import uuid
from typing import Any

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin


class StudyBoard(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "study_boards"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    nodes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    edges: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    viewport: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class DebateSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "debate_sessions"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    proposition: Mapped[str] = mapped_column(Text, nullable=False)
    user_stance: Mapped[str] = mapped_column(String(16), nullable=False, default="for")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    rubric_scores: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    summary_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)

    turns: Mapped[list["DebateTurn"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="DebateTurn.turn_index.asc()",
    )


class DebateTurn(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "debate_turns"

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("debate_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker: Mapped[str] = mapped_column(String(16), nullable=False)  # user | ai
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    critique_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    session: Mapped[DebateSession] = relationship(back_populates="turns")


class AudioSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "audio_sessions"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    mode: Mapped[str] = mapped_column(String(24), nullable=False)  # voice_tutor | podcast
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    source_document_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    transcript_segments: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    speech_provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="local_browser"
    )


class CodingChallenge(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "coding_challenges"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    concept_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("concepts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String(24), nullable=False, default="python")
    difficulty: Mapped[str] = mapped_column(String(24), nullable=False, default="medium")
    starter_code: Mapped[str] = mapped_column(Text, nullable=False)
    test_cases: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)


class CodingSubmission(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "coding_submissions"

    challenge_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("coding_challenges.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    passed_tests: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tests: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stdout: Mapped[str] = mapped_column(Text, nullable=False, default="")
    stderr: Mapped[str] = mapped_column(Text, nullable=False, default="")
    test_results: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    execution_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sandbox_provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="subprocess_isolated"
    )

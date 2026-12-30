"""Create adaptive gaps/recommendations, study planner, and analytics tables.

Revision ID: 0007_adaptive_planner_analytics
Revises: 0006_flashcards_quizzes_mastery
Create Date: 2026-12-31 01:55:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_adaptive_planner_analytics"
down_revision: str | None = "0006_flashcards_quizzes_mastery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts_cols() -> list[sa.Column[sa.DateTime]]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "learning_gaps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "concept_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("concepts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="medium"),
        sa.Column("current_mastery", sa.Float(), nullable=False, server_default="0"),
        sa.Column("retention_estimate", sa.Float(), nullable=False, server_default="0"),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="open"),
        sa.Column(
            "detected_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        *_ts_cols(),
        sa.UniqueConstraint(
            "workspace_id",
            "user_id",
            "concept_id",
            name="uq_learning_gaps_ws_user_concept",
        ),
    )
    op.create_index("ix_learning_gaps_workspace_id", "learning_gaps", ["workspace_id"])
    op.create_index("ix_learning_gaps_user_id", "learning_gaps", ["user_id"])
    op.create_index("ix_learning_gaps_concept_id", "learning_gaps", ["concept_id"])
    op.create_index("ix_learning_gaps_status", "learning_gaps", ["status"])

    op.create_table(
        "learning_recommendations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "concept_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("concepts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("action_type", sa.String(length=48), nullable=False),
        sa.Column("priority_score", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("estimated_minutes", sa.Integer(), nullable=False, server_default="15"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        *_ts_cols(),
    )
    op.create_index(
        "ix_learning_recommendations_workspace_id",
        "learning_recommendations",
        ["workspace_id"],
    )
    op.create_index("ix_learning_recommendations_user_id", "learning_recommendations", ["user_id"])
    op.create_index("ix_learning_recommendations_status", "learning_recommendations", ["status"])

    op.create_table(
        "study_goals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column("priority", sa.String(length=16), nullable=False, server_default="medium"),
        sa.Column("target_mastery", sa.Float(), nullable=False, server_default="80"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
        *_ts_cols(),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_study_goals_workspace_id", "study_goals", ["workspace_id"])
    op.create_index("ix_study_goals_user_id", "study_goals", ["user_id"])
    op.create_index("ix_study_goals_target_date", "study_goals", ["target_date"])
    op.create_index("ix_study_goals_status", "study_goals", ["status"])

    op.create_table(
        "user_availability",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("available_minutes", sa.Integer(), nullable=False, server_default="45"),
        sa.Column("preferred_start_hour", sa.Integer(), nullable=False, server_default="19"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_ts_cols(),
        sa.UniqueConstraint("user_id", "weekday", name="uq_user_availability_user_weekday"),
    )
    op.create_index("ix_user_availability_user_id", "user_availability", ["user_id"])

    op.create_table(
        "study_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "goal_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("study_goals.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "concept_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("concepts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column(
            "task_type", sa.String(length=32), nullable=False, server_default="concept_study"
        ),
        sa.Column("scheduled_date", sa.Date(), nullable=False),
        sa.Column("estimated_minutes", sa.Integer(), nullable=False, server_default="20"),
        sa.Column("priority_score", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_ts_cols(),
    )
    op.create_index("ix_study_tasks_workspace_id", "study_tasks", ["workspace_id"])
    op.create_index("ix_study_tasks_user_id", "study_tasks", ["user_id"])
    op.create_index("ix_study_tasks_scheduled_date", "study_tasks", ["scheduled_date"])
    op.create_index("ix_study_tasks_status", "study_tasks", ["status"])

    op.create_table(
        "study_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "task_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("study_tasks.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("duration_minutes", sa.Integer(), nullable=False, server_default="15"),
        sa.Column(
            "session_type", sa.String(length=32), nullable=False, server_default="planned_task"
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        *_ts_cols(),
    )
    op.create_index("ix_study_sessions_workspace_id", "study_sessions", ["workspace_id"])
    op.create_index("ix_study_sessions_user_id", "study_sessions", ["user_id"])

    op.create_table(
        "learning_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column(
            "event_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        *_ts_cols(),
    )
    op.create_index("ix_learning_events_workspace_id", "learning_events", ["workspace_id"])
    op.create_index("ix_learning_events_user_id", "learning_events", ["user_id"])
    op.create_index("ix_learning_events_event_type", "learning_events", ["event_type"])
    op.create_index("ix_learning_events_occurred_at", "learning_events", ["occurred_at"])

    op.create_table(
        "daily_learning_stats",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("stat_date", sa.Date(), nullable=False),
        sa.Column("study_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quizzes_completed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("flashcards_reviewed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tasks_completed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("avg_quiz_score", sa.Float(), nullable=True),
        *_ts_cols(),
        sa.UniqueConstraint("user_id", "stat_date", name="uq_daily_learning_stats_user_date"),
    )
    op.create_index("ix_daily_learning_stats_user_id", "daily_learning_stats", ["user_id"])
    op.create_index("ix_daily_learning_stats_stat_date", "daily_learning_stats", ["stat_date"])


def downgrade() -> None:
    op.drop_table("daily_learning_stats")
    op.drop_table("learning_events")
    op.drop_table("study_sessions")
    op.drop_table("study_tasks")
    op.drop_table("user_availability")
    op.drop_table("study_goals")
    op.drop_table("learning_recommendations")
    op.drop_table("learning_gaps")

from datetime import date, datetime

from pydantic import BaseModel


class DailyActivityPoint(BaseModel):
    date: date
    study_minutes: int
    flashcards_reviewed: int
    quizzes_completed: int
    tasks_completed: int
    avg_quiz_score: float | None = None


class MasteryChartItem(BaseModel):
    concept_name: str
    mastery_score: float
    evidence_count: int


class RecentLearningActivityItem(BaseModel):
    activity_type: str
    title: str
    metric: str
    occurred_at: datetime


class AnalyticsOverviewResponse(BaseModel):
    total_study_minutes_30d: int
    study_hours_30d: float
    current_streak_days: int
    documents_processed: int
    flashcards_reviewed_30d: int
    quizzes_completed_30d: int
    average_quiz_score: float | None = None
    average_mastery: float
    open_learning_gaps: int
    completed_tasks_30d: int
    daily_series: list[DailyActivityPoint]
    concept_mastery_chart: list[MasteryChartItem]
    recent_activities: list[RecentLearningActivityItem]

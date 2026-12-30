import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.adaptive.models import ConceptMastery, LearningGap
from app.modules.analytics.schemas import (
    AnalyticsOverviewResponse,
    DailyActivityPoint,
    MasteryChartItem,
    RecentLearningActivityItem,
)
from app.modules.assessments.models import Quiz, QuizAttempt
from app.modules.documents.models import Document
from app.modules.flashcards.models import FlashcardReview
from app.modules.knowledge.models import Concept
from app.modules.planner.models import StudySession, StudyTask


def _compute_streak(active_dates: set[date], today: date) -> int:
    if not active_dates:
        return 0
    cursor = today if today in active_dates else today - timedelta(days=1)
    if cursor not in active_dates:
        return 0
    streak = 0
    while cursor in active_dates:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


class AnalyticsService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_workspace_overview(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> AnalyticsOverviewResponse:
        """Aggregate real database records into learning analytics (zero fabricated metrics)."""
        now = datetime.now(UTC)
        today = now.date()
        since_30d = now - timedelta(days=30)

        docs_count = int(
            (
                await self.db.execute(
                    select(func.count(Document.id)).where(
                        Document.workspace_id == workspace_id,
                        Document.status == "completed",
                        Document.deleted_at.is_(None),
                    )
                )
            ).scalar()
            or 0
        )

        # Quiz attempts (finalized)
        quiz_rows = (
            await self.db.execute(
                select(QuizAttempt, Quiz.title)
                .join(Quiz, Quiz.id == QuizAttempt.quiz_id)
                .where(
                    QuizAttempt.workspace_id == workspace_id,
                    QuizAttempt.user_id == user_id,
                    QuizAttempt.status == "finalized",
                    QuizAttempt.submitted_at >= since_30d,
                )
                .order_by(QuizAttempt.submitted_at.desc())
            )
        ).all()

        # Flashcard reviews
        review_rows = list(
            (
                await self.db.execute(
                    select(FlashcardReview)
                    .where(
                        FlashcardReview.workspace_id == workspace_id,
                        FlashcardReview.user_id == user_id,
                        FlashcardReview.reviewed_at >= since_30d,
                    )
                    .order_by(FlashcardReview.reviewed_at.desc())
                )
            )
            .scalars()
            .all()
        )

        # Study sessions & completed tasks
        session_rows = list(
            (
                await self.db.execute(
                    select(StudySession)
                    .where(
                        StudySession.workspace_id == workspace_id,
                        StudySession.user_id == user_id,
                        StudySession.started_at >= since_30d,
                    )
                    .order_by(StudySession.started_at.desc())
                )
            )
            .scalars()
            .all()
        )

        completed_tasks_rows = list(
            (
                await self.db.execute(
                    select(StudyTask)
                    .where(
                        StudyTask.workspace_id == workspace_id,
                        StudyTask.user_id == user_id,
                        StudyTask.status == "completed",
                        StudyTask.completed_at >= since_30d,
                    )
                    .order_by(StudyTask.completed_at.desc())
                )
            )
            .scalars()
            .all()
        )

        # Mastery & open gaps
        mastery_rows = (
            await self.db.execute(
                select(ConceptMastery, Concept.name)
                .join(Concept, Concept.id == ConceptMastery.concept_id)
                .where(
                    ConceptMastery.workspace_id == workspace_id,
                    ConceptMastery.user_id == user_id,
                )
                .order_by(ConceptMastery.mastery_score.desc())
            )
        ).all()

        open_gaps = int(
            (
                await self.db.execute(
                    select(func.count(LearningGap.id)).where(
                        LearningGap.workspace_id == workspace_id,
                        LearningGap.user_id == user_id,
                        LearningGap.status == "open",
                    )
                )
            ).scalar()
            or 0
        )

        # Build daily buckets
        daily_minutes: dict[date, int] = defaultdict(int)
        daily_reviews: dict[date, int] = defaultdict(int)
        daily_quizzes: dict[date, int] = defaultdict(int)
        daily_tasks: dict[date, int] = defaultdict(int)
        daily_scores: dict[date, list[float]] = defaultdict(list)
        active_dates: set[date] = set()

        for attempt, _ in quiz_rows:
            if attempt.submitted_at:
                d = attempt.submitted_at.date()
                active_dates.add(d)
                daily_quizzes[d] += 1
                daily_scores[d].append(attempt.percentage)
                daily_minutes[d] += max(1, round(attempt.time_spent_seconds / 60))

        for rev in review_rows:
            d = rev.reviewed_at.date()
            active_dates.add(d)
            daily_reviews[d] += 1
            daily_minutes[d] += 1

        for sess in session_rows:
            d = sess.started_at.date()
            active_dates.add(d)
            daily_minutes[d] += max(1, sess.duration_minutes)

        for task in completed_tasks_rows:
            if task.completed_at:
                d = task.completed_at.date()
                active_dates.add(d)
                daily_tasks[d] += 1

        daily_series: list[DailyActivityPoint] = []
        for offset in range(13, -1, -1):
            day = today - timedelta(days=offset)
            day_scores = daily_scores.get(day, [])
            daily_series.append(
                DailyActivityPoint(
                    date=day,
                    study_minutes=daily_minutes.get(day, 0),
                    flashcards_reviewed=daily_reviews.get(day, 0),
                    quizzes_completed=daily_quizzes.get(day, 0),
                    tasks_completed=daily_tasks.get(day, 0),
                    avg_quiz_score=(
                        round(sum(day_scores) / len(day_scores), 1) if day_scores else None
                    ),
                )
            )

        total_minutes = sum(daily_minutes.values())
        all_quiz_scores = [a.percentage for a, _ in quiz_rows]
        avg_quiz = (
            round(sum(all_quiz_scores) / len(all_quiz_scores), 1) if all_quiz_scores else None
        )
        avg_mastery = (
            round(sum(cm.mastery_score for cm, _ in mastery_rows) / len(mastery_rows), 1)
            if mastery_rows
            else 0.0
        )

        # Recent activity feed combining real quizzes, tasks, and reviews
        recent: list[RecentLearningActivityItem] = []
        for attempt, quiz_title in quiz_rows[:5]:
            if attempt.submitted_at:
                recent.append(
                    RecentLearningActivityItem(
                        activity_type="quiz",
                        title=f"Completed quiz '{quiz_title}'",
                        metric=f"{attempt.percentage}%",
                        occurred_at=attempt.submitted_at,
                    )
                )
        for task in completed_tasks_rows[:5]:
            if task.completed_at:
                recent.append(
                    RecentLearningActivityItem(
                        activity_type="study_task",
                        title=f"Completed task '{task.title}'",
                        metric=f"{task.estimated_minutes} min",
                        occurred_at=task.completed_at,
                    )
                )
        for rev in review_rows[:5]:
            recent.append(
                RecentLearningActivityItem(
                    activity_type="flashcard_review",
                    title="Reviewed FSRS flashcard",
                    metric=f"Rating {rev.rating}/4 · next {rev.scheduled_days}d",
                    occurred_at=rev.reviewed_at,
                )
            )
        recent.sort(key=lambda item: item.occurred_at, reverse=True)

        return AnalyticsOverviewResponse(
            total_study_minutes_30d=total_minutes,
            study_hours_30d=round(total_minutes / 60.0, 2),
            current_streak_days=_compute_streak(active_dates, today),
            documents_processed=docs_count,
            flashcards_reviewed_30d=len(review_rows),
            quizzes_completed_30d=len(quiz_rows),
            average_quiz_score=avg_quiz,
            average_mastery=avg_mastery,
            open_learning_gaps=open_gaps,
            completed_tasks_30d=len(completed_tasks_rows),
            daily_series=daily_series,
            concept_mastery_chart=[
                MasteryChartItem(
                    concept_name=str(name),
                    mastery_score=cm.mastery_score,
                    evidence_count=cm.evidence_count,
                )
                for cm, name in mastery_rows[:10]
            ],
            recent_activities=recent[:10],
        )

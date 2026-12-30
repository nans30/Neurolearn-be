import uuid
from datetime import UTC, date, datetime, timedelta

from fastapi import status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.modules.adaptive.models import LearningGap
from app.modules.adaptive.service import AdaptiveService
from app.modules.analytics.models import DailyLearningStat, LearningEvent
from app.modules.flashcards.models import Flashcard
from app.modules.knowledge.models import Concept
from app.modules.planner.models import StudyGoal, StudySession, StudyTask, UserAvailability
from app.modules.planner.scheduler import (
    PlannedTaskCandidate,
    compute_deadline_urgency,
    schedule_tasks_deterministically,
)
from app.modules.planner.schemas import (
    AvailabilitySlotResponse,
    AvailabilityUpdateRequest,
    RescheduleResponse,
    ScheduleGenerateRequest,
    ScheduleGenerateResponse,
    StudyGoalCreateRequest,
    StudyGoalResponse,
    StudyTaskResponse,
    TaskCompleteRequest,
)
from app.modules.users.models import User

PRIORITY_WEIGHT = {"high": 1.0, "medium": 0.65, "low": 0.35}
SEVERITY_WEIGHT = {"high": 1.0, "medium": 0.65, "low": 0.35}


class PlannerService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create_goal(
        self,
        *,
        workspace_id: uuid.UUID,
        user: User,
        payload: StudyGoalCreateRequest,
    ) -> StudyGoalResponse:
        goal = StudyGoal(
            workspace_id=workspace_id,
            user_id=user.id,
            title=payload.title.strip(),
            description=payload.description.strip() if payload.description else None,
            target_date=payload.target_date,
            priority=payload.priority,
            target_mastery=payload.target_mastery,
        )
        self.db.add(goal)
        await self.db.commit()
        await self.db.refresh(goal)
        return StudyGoalResponse.model_validate(goal)

    async def list_goals(
        self,
        *,
        workspace_id: uuid.UUID,
        user: User,
    ) -> list[StudyGoalResponse]:
        rows = list(
            (
                await self.db.execute(
                    select(StudyGoal)
                    .where(
                        StudyGoal.workspace_id == workspace_id,
                        StudyGoal.user_id == user.id,
                        StudyGoal.deleted_at.is_(None),
                    )
                    .order_by(StudyGoal.target_date.asc().nulls_last(), StudyGoal.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [StudyGoalResponse.model_validate(g) for g in rows]

    async def delete_goal(
        self,
        *,
        workspace_id: uuid.UUID,
        user: User,
        goal_id: uuid.UUID,
    ) -> None:
        goal = (
            await self.db.execute(
                select(StudyGoal).where(
                    StudyGoal.id == goal_id,
                    StudyGoal.workspace_id == workspace_id,
                    StudyGoal.user_id == user.id,
                    StudyGoal.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if goal is None:
            raise AppError(
                code="GOAL_NOT_FOUND",
                message="Study goal not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        goal.deleted_at = datetime.now(UTC)
        await self.db.commit()

    async def get_availability(self, user: User) -> list[AvailabilitySlotResponse]:
        rows = list(
            (
                await self.db.execute(
                    select(UserAvailability)
                    .where(UserAvailability.user_id == user.id)
                    .order_by(UserAvailability.weekday.asc())
                )
            )
            .scalars()
            .all()
        )
        by_day = {r.weekday: r for r in rows}
        default_minutes = user.profile.daily_study_minutes if user.profile else 45
        return [
            AvailabilitySlotResponse(
                weekday=day,
                available_minutes=by_day[day].available_minutes
                if day in by_day
                else default_minutes,
                preferred_start_hour=by_day[day].preferred_start_hour if day in by_day else 19,
                is_active=by_day[day].is_active if day in by_day else True,
            )
            for day in range(7)
        ]

    async def update_availability(
        self,
        user: User,
        payload: AvailabilityUpdateRequest,
    ) -> list[AvailabilitySlotResponse]:
        existing_rows = list(
            (
                await self.db.execute(
                    select(UserAvailability).where(UserAvailability.user_id == user.id)
                )
            )
            .scalars()
            .all()
        )
        by_day = {r.weekday: r for r in existing_rows}

        for slot in payload.slots:
            if slot.weekday in by_day:
                row = by_day[slot.weekday]
                row.available_minutes = slot.available_minutes
                row.preferred_start_hour = slot.preferred_start_hour
                row.is_active = slot.is_active
            else:
                self.db.add(
                    UserAvailability(
                        user_id=user.id,
                        weekday=slot.weekday,
                        available_minutes=slot.available_minutes,
                        preferred_start_hour=slot.preferred_start_hour,
                        is_active=slot.is_active,
                    )
                )
        await self.db.commit()
        return await self.get_availability(user)

    async def generate_schedule(
        self,
        *,
        workspace_id: uuid.UUID,
        user: User,
        payload: ScheduleGenerateRequest,
    ) -> ScheduleGenerateResponse:
        """Deterministically generate a weekly study schedule from gaps, goals, and availability."""
        today = datetime.now(UTC).date()
        end_date = today + timedelta(days=payload.days - 1)

        # Ensure adaptive gaps are up to date before scheduling
        await AdaptiveService(self.db).analyze_workspace(
            workspace_id=workspace_id,
            user_id=user.id,
        )

        # Clear upcoming pending tasks for this workspace so re-generation is idempotent
        await self.db.execute(
            delete(StudyTask).where(
                StudyTask.workspace_id == workspace_id,
                StudyTask.user_id == user.id,
                StudyTask.status == "pending",
                StudyTask.scheduled_date >= today,
                StudyTask.scheduled_date <= end_date,
            )
        )

        avail_slots = await self.get_availability(user)
        availability_by_weekday = {
            s.weekday: (s.available_minutes if s.is_active else 0) for s in avail_slots
        }

        goals = list(
            (
                await self.db.execute(
                    select(StudyGoal).where(
                        StudyGoal.workspace_id == workspace_id,
                        StudyGoal.user_id == user.id,
                        StudyGoal.status == "active",
                        StudyGoal.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        primary_goal = goals[0] if goals else None
        goal_boost = (
            max(
                0.5 * PRIORITY_WEIGHT.get(g.priority, 0.5)
                + 0.5 * compute_deadline_urgency(g.target_date, today)
                for g in goals
            )
            if goals
            else 0.3
        )

        candidates: list[PlannedTaskCandidate] = []

        # 1. Due FSRS flashcards always get high priority
        due_cards = int(
            (
                await self.db.execute(
                    select(func.count(Flashcard.id)).where(
                        Flashcard.workspace_id == workspace_id,
                        Flashcard.deleted_at.is_(None),
                        Flashcard.due_at <= datetime.now(UTC),
                    )
                )
            ).scalar()
            or 0
        )
        if due_cards > 0:
            candidates.append(
                PlannedTaskCandidate(
                    title=f"FSRS Flashcard Review ({due_cards} due cards)",
                    task_type="flashcard_review",
                    estimated_minutes=min(30, max(10, due_cards * 2)),
                    priority_score=round(min(1.0, 0.85 + 0.15 * goal_boost), 3),
                    goal_id=primary_goal.id if primary_goal else None,
                    notes="Scheduled first to protect spaced-repetition memory stability.",
                )
            )

        # 2. Open learning gaps -> targeted concept study + verification quiz tasks
        gap_rows = (
            await self.db.execute(
                select(LearningGap, Concept)
                .join(Concept, Concept.id == LearningGap.concept_id)
                .where(
                    LearningGap.workspace_id == workspace_id,
                    LearningGap.user_id == user.id,
                    LearningGap.status == "open",
                )
                .order_by(LearningGap.current_mastery.asc())
                .limit(8)
            )
        ).all()

        for gap, concept in gap_rows:
            sev_w = SEVERITY_WEIGHT.get(gap.severity, 0.5)
            p_score = round(
                min(1.0, 0.55 * sev_w + 0.25 * concept.importance_score + 0.20 * goal_boost), 3
            )
            candidates.append(
                PlannedTaskCandidate(
                    title=f"Study '{concept.name}' ({gap.severity} gap)",
                    task_type="concept_study",
                    estimated_minutes=20 if gap.severity == "high" else 15,
                    priority_score=p_score,
                    concept_id=concept.id,
                    goal_id=primary_goal.id if primary_goal else None,
                    notes=gap.reason,
                )
            )
            if gap.severity in {"high", "medium"}:
                candidates.append(
                    PlannedTaskCandidate(
                        title=f"Practice Quiz: {concept.name}",
                        task_type="quiz_practice",
                        estimated_minutes=15,
                        priority_score=round(max(0.1, p_score - 0.08), 3),
                        concept_id=concept.id,
                        goal_id=primary_goal.id if primary_goal else None,
                        notes="Verify recall with a deterministic concept check.",
                    )
                )

        # 3. Active study goal milestone task if few gaps exist
        for goal in goals[:3]:
            urgency = compute_deadline_urgency(goal.target_date, today)
            candidates.append(
                PlannedTaskCandidate(
                    title=f"Goal Checkpoint: {goal.title}",
                    task_type="document_review",
                    estimated_minutes=25,
                    priority_score=round(
                        0.5 * PRIORITY_WEIGHT.get(goal.priority, 0.6) + 0.5 * urgency, 3
                    ),
                    goal_id=goal.id,
                    notes=goal.description or f"Target mastery: {round(goal.target_mastery)}%",
                )
            )

        scheduled_slots = schedule_tasks_deterministically(
            candidates=candidates,
            availability_by_weekday=availability_by_weekday,
            start_date=today,
            horizon_days=payload.days,
        )

        created_tasks: list[StudyTask] = []
        for slot in scheduled_slots:
            task = StudyTask(
                workspace_id=workspace_id,
                user_id=user.id,
                goal_id=slot.candidate.goal_id,
                concept_id=slot.candidate.concept_id,
                title=slot.candidate.title,
                task_type=slot.candidate.task_type,
                scheduled_date=slot.scheduled_date,
                estimated_minutes=slot.candidate.estimated_minutes,
                priority_score=slot.candidate.priority_score,
                status="pending",
                notes=slot.candidate.notes,
            )
            self.db.add(task)
            created_tasks.append(task)

        await self.db.commit()
        for t in created_tasks:
            await self.db.refresh(t)

        return ScheduleGenerateResponse(
            tasks_created=len(created_tasks),
            total_scheduled_minutes=sum(t.estimated_minutes for t in created_tasks),
            start_date=today,
            end_date=end_date,
            tasks=[StudyTaskResponse.model_validate(t) for t in created_tasks],
        )

    async def reschedule_missed_tasks(
        self,
        *,
        workspace_id: uuid.UUID,
        user: User,
    ) -> RescheduleResponse:
        """Deterministically reschedule overdue pending tasks into upcoming available slots."""
        today = datetime.now(UTC).date()
        overdue = list(
            (
                await self.db.execute(
                    select(StudyTask)
                    .where(
                        StudyTask.workspace_id == workspace_id,
                        StudyTask.user_id == user.id,
                        StudyTask.status == "pending",
                        StudyTask.scheduled_date < today,
                    )
                    .order_by(StudyTask.priority_score.desc())
                )
            )
            .scalars()
            .all()
        )
        if not overdue:
            return RescheduleResponse(rescheduled_count=0, tasks=[])

        avail_slots = await self.get_availability(user)
        availability_by_weekday = {
            s.weekday: (s.available_minutes if s.is_active else 0) for s in avail_slots
        }

        upcoming_rows = list(
            (
                await self.db.execute(
                    select(StudyTask).where(
                        StudyTask.workspace_id == workspace_id,
                        StudyTask.user_id == user.id,
                        StudyTask.status == "pending",
                        StudyTask.scheduled_date >= today,
                        StudyTask.scheduled_date <= today + timedelta(days=6),
                    )
                )
            )
            .scalars()
            .all()
        )
        used_by_date: dict[date, int] = {}
        for row in upcoming_rows:
            used_by_date[row.scheduled_date] = (
                used_by_date.get(row.scheduled_date, 0) + row.estimated_minutes
            )

        candidates = [
            PlannedTaskCandidate(
                title=t.title,
                task_type=t.task_type,
                estimated_minutes=t.estimated_minutes,
                priority_score=min(1.0, t.priority_score + 0.1),
                concept_id=t.concept_id,
                goal_id=t.goal_id,
                notes=t.notes,
            )
            for t in overdue
        ]
        slots = schedule_tasks_deterministically(
            candidates=candidates,
            availability_by_weekday=availability_by_weekday,
            start_date=today,
            horizon_days=7,
            existing_minutes_by_date=used_by_date,
        )

        updated_tasks: list[StudyTask] = []
        for task, slot in zip(overdue, slots, strict=False):
            task.scheduled_date = slot.scheduled_date
            task.notes = f"Auto-rescheduled to {slot.scheduled_date.isoformat()}."
            updated_tasks.append(task)

        await self.db.commit()
        for t in updated_tasks:
            await self.db.refresh(t)
        return RescheduleResponse(
            rescheduled_count=len(updated_tasks),
            tasks=[StudyTaskResponse.model_validate(t) for t in updated_tasks],
        )

    async def list_tasks(
        self,
        *,
        workspace_id: uuid.UUID,
        user: User,
        status_filter: str | None = None,
    ) -> list[StudyTaskResponse]:
        filters = [
            StudyTask.workspace_id == workspace_id,
            StudyTask.user_id == user.id,
        ]
        if status_filter:
            filters.append(StudyTask.status == status_filter)
        rows = list(
            (
                await self.db.execute(
                    select(StudyTask)
                    .where(*filters)
                    .order_by(StudyTask.scheduled_date.asc(), StudyTask.priority_score.desc())
                    .limit(100)
                )
            )
            .scalars()
            .all()
        )
        return [StudyTaskResponse.model_validate(t) for t in rows]

    async def complete_task(
        self,
        *,
        workspace_id: uuid.UUID,
        user: User,
        task_id: uuid.UUID,
        payload: TaskCompleteRequest,
    ) -> StudyTaskResponse:
        task = (
            await self.db.execute(
                select(StudyTask).where(
                    StudyTask.id == task_id,
                    StudyTask.workspace_id == workspace_id,
                    StudyTask.user_id == user.id,
                )
            )
        ).scalar_one_or_none()
        if task is None:
            raise AppError(
                code="TASK_NOT_FOUND",
                message="Study task not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        now = datetime.now(UTC)
        duration = payload.actual_minutes or task.estimated_minutes
        if task.status != "completed":
            task.status = "completed"
            task.completed_at = now
            self.db.add(
                StudySession(
                    workspace_id=workspace_id,
                    user_id=user.id,
                    task_id=task.id,
                    duration_minutes=duration,
                    session_type=task.task_type,
                    started_at=now - timedelta(minutes=duration),
                    ended_at=now,
                )
            )
            self.db.add(
                LearningEvent(
                    workspace_id=workspace_id,
                    user_id=user.id,
                    event_type="study_task_completed",
                    duration_seconds=duration * 60,
                    event_metadata={"task_id": str(task.id), "task_type": task.task_type},
                    occurred_at=now,
                )
            )

            today = now.date()
            stat = (
                await self.db.execute(
                    select(DailyLearningStat).where(
                        DailyLearningStat.user_id == user.id,
                        DailyLearningStat.stat_date == today,
                    )
                )
            ).scalar_one_or_none()
            if stat is None:
                self.db.add(
                    DailyLearningStat(
                        user_id=user.id,
                        workspace_id=workspace_id,
                        stat_date=today,
                        study_minutes=duration,
                        tasks_completed=1,
                    )
                )
            else:
                stat.study_minutes += duration
                stat.tasks_completed += 1

            await self.db.commit()
            await self.db.refresh(task)

        return StudyTaskResponse.model_validate(task)

"""Deterministic Intelligent Study Planner Scheduler (non-LLM).

Packs prioritized study tasks into the user's weekly availability slots while
respecting deadlines, learning gaps, due FSRS flashcards, and daily time budgets.
"""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(slots=True)
class PlannedTaskCandidate:
    title: str
    task_type: str
    estimated_minutes: int
    priority_score: float
    concept_id: uuid.UUID | None = None
    goal_id: uuid.UUID | None = None
    notes: str | None = None


@dataclass(slots=True)
class ScheduledTaskSlot:
    candidate: PlannedTaskCandidate
    scheduled_date: date


def compute_deadline_urgency(target_date: date | None, today: date) -> float:
    if target_date is None:
        return 0.25
    days_left = (target_date - today).days
    if days_left <= 3:
        return 1.0
    if days_left <= 7:
        return 0.8
    if days_left <= 14:
        return 0.55
    return 0.3


def schedule_tasks_deterministically(
    *,
    candidates: list[PlannedTaskCandidate],
    availability_by_weekday: dict[int, int],
    start_date: date,
    horizon_days: int = 7,
    existing_minutes_by_date: dict[date, int] | None = None,
) -> list[ScheduledTaskSlot]:
    """Deterministically assign prioritized candidates to daily capacity buckets."""
    ordered = sorted(
        candidates,
        key=lambda c: (-c.priority_score, c.estimated_minutes, c.title),
    )

    remaining_capacity: dict[date, int] = {}
    used_map = existing_minutes_by_date or {}
    dates = [start_date + timedelta(days=offset) for offset in range(horizon_days)]
    for day in dates:
        day_budget = availability_by_weekday.get(day.weekday(), 45)
        remaining_capacity[day] = max(0, day_budget - used_map.get(day, 0))

    scheduled: list[ScheduledTaskSlot] = []
    for candidate in ordered:
        chosen_day: date | None = None
        for day in dates:
            if remaining_capacity[day] >= candidate.estimated_minutes:
                chosen_day = day
                break
        if chosen_day is None:
            # Place into the day with the largest positive remaining budget if any exists
            best_day = max(dates, key=lambda d: remaining_capacity[d])
            if remaining_capacity[best_day] > 0:
                chosen_day = best_day
        if chosen_day is None:
            break

        remaining_capacity[chosen_day] = max(
            0, remaining_capacity[chosen_day] - candidate.estimated_minutes
        )
        scheduled.append(ScheduledTaskSlot(candidate=candidate, scheduled_date=chosen_day))

    return scheduled

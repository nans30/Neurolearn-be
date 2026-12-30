"""Deterministic FSRS-4.5 Spaced Repetition Scheduler.

Implements the Free Spaced Repetition Scheduler (FSRS-4.5) core equations:
- Initial stability S0(G) and difficulty D0(G) for ratings 1..4 (Again, Hard, Good, Easy)
- Retrievability R(t, S) = (1 + FACTOR * t / S)^DECAY
- Next stability on recall vs lapse and mean-reverting difficulty updates
- Target retention interval calculation
"""

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

# FSRS-4.5 default published parameters (w0..w18)
FSRS_W: tuple[float, ...] = (
    0.40255,
    1.18385,
    3.173,
    15.69105,
    7.1949,
    0.5345,
    1.4604,
    0.0046,
    1.54575,
    0.1192,
    1.01925,
    1.9395,
    0.11,
    0.29605,
    2.2698,
    0.2315,
    2.9898,
    0.51655,
    0.6621,
)
DECAY = -0.5
FACTOR = 19.0 / 81.0
REQUEST_RETENTION = 0.9
MAX_INTERVAL_DAYS = 365


@dataclass(slots=True)
class FSRSCardState:
    stability: float
    difficulty: float
    elapsed_days: float
    scheduled_days: int
    reps: int
    lapses: int
    state: str
    last_reviewed_at: datetime | None


@dataclass(slots=True)
class FSRSUpdateResult:
    stability: float
    difficulty: float
    elapsed_days: float
    scheduled_days: int
    reps: int
    lapses: int
    state: str
    due_at: datetime
    retrievability: float


def _clamp_difficulty(val: float) -> float:
    return round(min(10.0, max(1.0, val)), 4)


def _init_stability(rating: int) -> float:
    return max(0.1, FSRS_W[rating - 1])


def _init_difficulty(rating: int) -> float:
    return _clamp_difficulty(FSRS_W[4] - math.exp(FSRS_W[5] * (rating - 1)) + 1.0)


def compute_retrievability(elapsed_days: float, stability: float) -> float:
    if stability <= 0.0:
        return 0.0
    return (1.0 + FACTOR * max(0.0, elapsed_days) / stability) ** DECAY


def _next_interval(stability: float) -> int:
    raw = (stability / FACTOR) * (REQUEST_RETENTION ** (1.0 / DECAY) - 1.0)
    return min(MAX_INTERVAL_DAYS, max(1, round(raw)))


def _next_difficulty(d: float, rating: int) -> float:
    next_d = d - FSRS_W[6] * (rating - 3)
    # Mean reversion toward D0(Good=3)
    d0_good = _init_difficulty(3)
    return _clamp_difficulty(FSRS_W[7] * d0_good + (1.0 - FSRS_W[7]) * next_d)


def _next_recall_stability(d: float, s: float, r: float, rating: int) -> float:
    hard_penalty = FSRS_W[15] if rating == 2 else 1.0
    easy_bonus = FSRS_W[16] if rating == 4 else 1.0
    growth = (
        math.exp(FSRS_W[8])
        * (11.0 - d)
        * (s ** (-FSRS_W[9]))
        * (math.exp((1.0 - r) * FSRS_W[10]) - 1.0)
        * hard_penalty
        * easy_bonus
    )
    return round(max(0.1, s * (1.0 + growth)), 4)


def _next_forget_stability(d: float, s: float, r: float) -> float:
    new_s = (
        FSRS_W[11]
        * (d ** (-FSRS_W[12]))
        * ((s + 1.0) ** FSRS_W[13] - 1.0)
        * math.exp((1.0 - r) * FSRS_W[14])
    )
    return round(max(0.1, min(s, new_s)), 4)


def schedule_fsrs_review(
    card: FSRSCardState,
    *,
    rating: int,
    now: datetime | None = None,
) -> FSRSUpdateResult:
    """Compute the next deterministic FSRS-4.5 review state for rating in {1, 2, 3, 4}."""
    if rating not in (1, 2, 3, 4):
        raise ValueError("Rating must be 1 (Again), 2 (Hard), 3 (Good), or 4 (Easy).")

    review_time = now or datetime.now(UTC)
    elapsed_days = 0.0
    if card.last_reviewed_at is not None:
        delta = review_time - card.last_reviewed_at
        elapsed_days = max(0.0, delta.total_seconds() / 86400.0)

    if card.state == "new" or card.stability <= 0.0:
        stability = round(_init_stability(rating), 4)
        difficulty = _init_difficulty(rating)
        retrievability = 1.0
        reps = card.reps + 1
        lapses = card.lapses + (1 if rating == 1 else 0)
        if rating == 1:
            next_state = "learning"
            scheduled_days = 0
            due_at = review_time + timedelta(minutes=10)
        elif rating == 2:
            next_state = "learning"
            scheduled_days = 1
            due_at = review_time + timedelta(days=1)
        else:
            next_state = "review"
            scheduled_days = _next_interval(stability)
            due_at = review_time + timedelta(days=scheduled_days)
    else:
        retrievability = round(compute_retrievability(elapsed_days, card.stability), 4)
        difficulty = _next_difficulty(card.difficulty, rating)
        reps = card.reps + 1
        if rating == 1:
            stability = _next_forget_stability(difficulty, card.stability, retrievability)
            lapses = card.lapses + 1
            next_state = "relearning"
            scheduled_days = 0
            due_at = review_time + timedelta(minutes=10)
        else:
            stability = _next_recall_stability(difficulty, card.stability, retrievability, rating)
            lapses = card.lapses
            next_state = "review"
            scheduled_days = _next_interval(stability)
            due_at = review_time + timedelta(days=scheduled_days)

    return FSRSUpdateResult(
        stability=stability,
        difficulty=difficulty,
        elapsed_days=round(elapsed_days, 4),
        scheduled_days=scheduled_days,
        reps=reps,
        lapses=lapses,
        state=next_state,
        due_at=due_at,
        retrievability=retrievability,
    )

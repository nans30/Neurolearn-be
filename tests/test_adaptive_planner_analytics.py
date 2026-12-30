import os
import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from app.core.config import get_settings
from app.core.database import get_session_factory
from app.integrations.ai.embeddings import get_embedding_provider
from app.modules.adaptive.service import estimate_retention
from app.modules.planner.models import StudyTask
from app.modules.planner.scheduler import PlannedTaskCandidate, schedule_tasks_deterministically
from app.modules.users.models import User
from sqlalchemy import delete, update


def test_retention_decay_and_deterministic_planner_algorithm() -> None:
    now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
    fresh = estimate_retention(
        mastery_score=80.0,
        evidence_count=2,
        last_evidence_at=now,
        now=now,
    )
    stale = estimate_retention(
        mastery_score=80.0,
        evidence_count=2,
        last_evidence_at=now - timedelta(days=10),
        now=now,
    )
    assert fresh == 80.0
    assert 0.0 < stale < fresh

    start = date(2026, 12, 28)  # Monday (weekday=0)
    candidates = [
        PlannedTaskCandidate("High Gap A", "concept_study", 25, 0.95),
        PlannedTaskCandidate("High Gap B", "quiz_practice", 25, 0.85),
        PlannedTaskCandidate("Medium Gap C", "flashcard_review", 20, 0.65),
    ]
    # Monday has only 30 min -> High Gap A goes Mon, High Gap B + C go Tue (60 min)
    avail = {0: 30, 1: 60, 2: 30, 3: 30, 4: 30, 5: 30, 6: 30}
    slots = schedule_tasks_deterministically(
        candidates=candidates,
        availability_by_weekday=avail,
        start_date=start,
        horizon_days=7,
    )
    assert len(slots) == 3
    assert slots[0].candidate.title == "High Gap A" and slots[0].scheduled_date == start
    assert slots[1].scheduled_date == start + timedelta(days=1)
    assert slots[2].scheduled_date == start + timedelta(days=1)


@pytest.mark.asyncio
async def test_adaptive_planner_reschedule_and_real_analytics_e2e(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INGESTION_EXECUTION_MODE", "background")
    monkeypatch.setenv("AI_EMBEDDING_PROVIDER", "local_hash")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()

    email = f"phase67.{uuid.uuid4().hex[:8]}@neurolearn.dev"
    try:
        reg = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "Password123!", "full_name": "Planner Student"},
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['tokens']['access_token']}"}

        ws = await client.post(
            "/api/v1/workspaces",
            headers=headers,
            json={"name": "Systems Engineering", "category": "engineering", "color": "amber"},
        )
        assert ws.status_code == 201
        ws_id = ws.json()["id"]

        # Seed knowledge + flashcard + quiz evidence
        doc = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/text",
            headers=headers,
            json={
                "title": "Distributed Consensus",
                "content": (
                    "Raft Consensus is a consensus algorithm designed for understandability "
                    "using leader election and log replication.\n\n"
                    "Quorum Replication is a fault-tolerant strategy requiring majority "
                    "acknowledgement for consistent reads and writes."
                ),
            },
        )
        assert doc.status_code == 201

        deck = await client.post(
            f"/api/v1/workspaces/{ws_id}/flashcards/decks",
            headers=headers,
            json={"title": "Consensus Cards", "auto_generate": True, "card_count": 3},
        )
        assert deck.status_code == 201
        card_id = deck.json()["cards"][0]["id"]
        # Rate "Again" (1) to trigger a high-severity learning gap
        rev = await client.post(
            f"/api/v1/workspaces/{ws_id}/flashcards/cards/{card_id}/review",
            headers=headers,
            json={"rating": 1},
        )
        assert rev.status_code == 200

        # 1. Adaptive Engine detects gaps, builds recommendations & dynamic learning path
        adaptive = await client.post(
            f"/api/v1/workspaces/{ws_id}/adaptive/analyze",
            headers=headers,
        )
        assert adaptive.status_code == 200, adaptive.text
        ad_body = adaptive.json()
        assert ad_body["open_gaps_count"] >= 1
        assert len(ad_body["recommendations"]) >= 1
        assert len(ad_body["learning_path"]) >= 1

        rec_id = ad_body["recommendations"][0]["id"]
        rec_upd = await client.patch(
            f"/api/v1/workspaces/{ws_id}/adaptive/recommendations/{rec_id}",
            headers=headers,
            json={"status": "completed"},
        )
        assert rec_upd.status_code == 200 and rec_upd.json()["status"] == "completed"

        # 2. Study Planner: create goal, set availability, deterministically generate schedule
        goal = await client.post(
            f"/api/v1/workspaces/{ws_id}/planner/goals",
            headers=headers,
            json={
                "title": "Pass Distributed Systems Midterm",
                "target_date": (datetime.now(UTC).date() + timedelta(days=5)).isoformat(),
                "priority": "high",
                "target_mastery": 85.0,
            },
        )
        assert goal.status_code == 201

        avail = await client.put(
            f"/api/v1/workspaces/{ws_id}/planner/availability",
            headers=headers,
            json={
                "slots": [
                    {"weekday": d, "available_minutes": 45, "preferred_start_hour": 19}
                    for d in range(7)
                ]
            },
        )
        assert avail.status_code == 200 and len(avail.json()) == 7

        schedule = await client.post(
            f"/api/v1/workspaces/{ws_id}/planner/generate",
            headers=headers,
            json={"days": 7},
        )
        assert schedule.status_code == 200, schedule.text
        sched_body = schedule.json()
        assert sched_body["tasks_created"] >= 2
        first_task_id = sched_body["tasks"][0]["id"]
        second_task_id = sched_body["tasks"][1]["id"]

        # Complete first task -> records StudySession & DailyLearningStat
        done_task = await client.patch(
            f"/api/v1/workspaces/{ws_id}/planner/tasks/{first_task_id}/complete",
            headers=headers,
            json={"actual_minutes": 20},
        )
        assert done_task.status_code == 200
        assert done_task.json()["status"] == "completed"

        # Backdate second task to simulate missed task, then test auto-reschedule
        session_factory = get_session_factory()
        yesterday = datetime.now(UTC).date() - timedelta(days=1)
        async with session_factory() as db:
            await db.execute(
                update(StudyTask)
                .where(StudyTask.id == uuid.UUID(second_task_id))
                .values(scheduled_date=yesterday)
            )
            await db.commit()

        resched = await client.post(
            f"/api/v1/workspaces/{ws_id}/planner/reschedule",
            headers=headers,
        )
        assert resched.status_code == 200
        assert resched.json()["rescheduled_count"] == 1
        assert resched.json()["tasks"][0]["scheduled_date"] >= datetime.now(UTC).date().isoformat()

        # 3. Real Analytics reflects actual DB records (zero fabricated stats)
        analytics = await client.get(
            f"/api/v1/workspaces/{ws_id}/analytics/overview",
            headers=headers,
        )
        assert analytics.status_code == 200, analytics.text
        an_body = analytics.json()
        assert an_body["documents_processed"] == 1
        assert an_body["flashcards_reviewed_30d"] >= 1
        assert an_body["completed_tasks_30d"] == 1
        assert an_body["total_study_minutes_30d"] >= 20
        assert an_body["current_streak_days"] >= 1
        assert len(an_body["daily_series"]) == 14
    finally:
        os.environ.pop("INGESTION_EXECUTION_MODE", None)
        os.environ.pop("AI_EMBEDDING_PROVIDER", None)
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
        session_factory = get_session_factory()
        async with session_factory() as db:
            await db.execute(delete(User).where(User.email == email))
            await db.commit()

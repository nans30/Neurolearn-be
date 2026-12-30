import os
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from app.core.config import get_settings
from app.core.database import get_session_factory
from app.integrations.ai.embeddings import get_embedding_provider
from app.modules.assessments.scoring import score_question
from app.modules.flashcards.fsrs import FSRSCardState, schedule_fsrs_review
from app.modules.users.models import User
from sqlalchemy import delete


def test_fsrs_algorithm_schedules_deterministic_intervals() -> None:
    now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
    new_card = FSRSCardState(
        stability=0.0,
        difficulty=5.0,
        elapsed_days=0.0,
        scheduled_days=0,
        reps=0,
        lapses=0,
        state="new",
        last_reviewed_at=None,
    )

    good1 = schedule_fsrs_review(new_card, rating=3, now=now)
    assert good1.state == "review"
    assert good1.scheduled_days >= 1
    assert good1.stability > 0

    # Reviewing again later with Easy increases interval further
    later = now + timedelta(days=good1.scheduled_days)
    card2 = FSRSCardState(
        stability=good1.stability,
        difficulty=good1.difficulty,
        elapsed_days=good1.elapsed_days,
        scheduled_days=good1.scheduled_days,
        reps=good1.reps,
        lapses=good1.lapses,
        state=good1.state,
        last_reviewed_at=now,
    )
    easy2 = schedule_fsrs_review(card2, rating=4, now=later)
    assert easy2.scheduled_days > good1.scheduled_days
    assert easy2.stability > good1.stability

    # Forgetting (Again=1) increments lapses and moves to relearning
    lapsed = schedule_fsrs_review(card2, rating=1, now=later)
    assert lapsed.state == "relearning"
    assert lapsed.lapses == 1
    assert lapsed.scheduled_days == 0


def test_deterministic_and_rubric_scoring() -> None:
    mc_ok = score_question(
        question_type="multiple_choice",
        correct_answer="Stack",
        submitted_answer="  stack ",
        points=1.0,
    )
    assert mc_ok.is_correct is True and mc_ok.points_earned == 1.0

    ms_ok = score_question(
        question_type="multiple_select",
        correct_answer=["Array", "Queue"],
        submitted_answer=["queue", "array"],
        points=2.0,
    )
    assert ms_ok.is_correct is True and ms_ok.points_earned == 2.0

    rubric_ok = score_question(
        question_type="short_answer",
        correct_answer="Last-In First-Out constant time push and pop",
        rubric="LIFO Last-In First-Out push pop constant time",
        submitted_answer="A stack uses Last-In First-Out order for push and pop in constant time.",
        points=2.0,
    )
    assert rubric_ok.is_correct is True and rubric_ok.points_earned > 1.5


@pytest.mark.asyncio
async def test_flashcards_quiz_immutability_and_mastery_feedback_loop(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INGESTION_EXECUTION_MODE", "background")
    monkeypatch.setenv("AI_EMBEDDING_PROVIDER", "local_hash")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()

    email = f"phase5.{uuid.uuid4().hex[:8]}@neurolearn.dev"
    try:
        reg = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "Password123!", "full_name": "Adaptive Learner"},
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['tokens']['access_token']}"}

        ws = await client.post(
            "/api/v1/workspaces",
            headers=headers,
            json={
                "name": "Data Structures Practice",
                "category": "computer_science",
                "color": "teal",
            },
        )
        assert ws.status_code == 201
        ws_id = ws.json()["id"]

        # Ingest study notes so concepts are extracted into Knowledge Engine
        doc = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/text",
            headers=headers,
            json={
                "title": "Core Structures",
                "content": (
                    "Stack is a linear structure using Last-In First-Out ordering "
                    "for function calls.\n\n"
                    "Queue is a linear structure using First-In First-Out ordering "
                    "for scheduling.\n\n"
                    "Binary Heap is a complete binary tree supporting logarithmic "
                    "priority extraction."
                ),
            },
        )
        assert doc.status_code == 201

        # 1. Auto-generate Flashcard deck from workspace concepts & review a card with FSRS
        deck_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/flashcards/decks",
            headers=headers,
            json={"title": "DS Flashcards", "auto_generate": True, "card_count": 5},
        )
        assert deck_res.status_code == 201, deck_res.text
        deck_body = deck_res.json()
        assert deck_body["total_cards"] >= 2
        first_card_id = deck_body["cards"][0]["id"]

        review_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/flashcards/cards/{first_card_id}/review",
            headers=headers,
            json={"rating": 3},
        )
        assert review_res.status_code == 200
        rev_body = review_res.json()
        assert rev_body["card"]["state"] == "review"
        assert rev_body["scheduled_days"] >= 1
        assert rev_body["mastery_updated"] is True

        # 2. Auto-generate Quiz from workspace concepts, start attempt, submit answers
        quiz_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/assessments/quizzes",
            headers=headers,
            json={"title": "DS Mastery Check", "auto_generate": True, "question_count": 3},
        )
        assert quiz_res.status_code == 201, quiz_res.text
        quiz_body = quiz_res.json()
        quiz_id = quiz_body["id"]
        assert len(quiz_body["questions"]) >= 2

        attempt_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/assessments/quizzes/{quiz_id}/attempts",
            headers=headers,
        )
        assert attempt_res.status_code == 201
        attempt_id = attempt_res.json()["id"]

        submitted_answers = [
            {
                "question_id": q["id"],
                "answer": q["options"][0] if q["options"] else "Last-In First-Out linear structure",
            }
            for q in quiz_body["questions"]
        ]
        submit_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/assessments/attempts/{attempt_id}/submit",
            headers=headers,
            json={"answers": submitted_answers, "time_spent_seconds": 42},
        )
        assert submit_res.status_code == 200, submit_res.text
        sub_body = submit_res.json()
        assert sub_body["status"] == "finalized"
        assert sub_body["mastery_updates"] >= 2
        assert len(sub_body["answers"]) == len(quiz_body["questions"])

        # 3. Finalized attempts are strictly immutable (409 on re-submit)
        resubmit = await client.post(
            f"/api/v1/workspaces/{ws_id}/assessments/attempts/{attempt_id}/submit",
            headers=headers,
            json={"answers": submitted_answers, "time_spent_seconds": 50},
        )
        assert resubmit.status_code == 409
        assert resubmit.json()["error"]["code"] == "ATTEMPT_ALREADY_FINALIZED"

        # 4. Concept Mastery reflects real quiz + flashcard evidence AND preserves history
        mastery_res = await client.get(
            f"/api/v1/workspaces/{ws_id}/adaptive/mastery",
            headers=headers,
        )
        assert mastery_res.status_code == 200
        m_body = mastery_res.json()
        assert m_body["tracked_concepts"] >= 2
        assert len(m_body["recent_history"]) >= 3
    finally:
        os.environ.pop("INGESTION_EXECUTION_MODE", None)
        os.environ.pop("AI_EMBEDDING_PROVIDER", None)
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
        session_factory = get_session_factory()
        async with session_factory() as db:
            await db.execute(delete(User).where(User.email == email))
            await db.commit()

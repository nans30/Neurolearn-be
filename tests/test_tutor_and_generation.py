import os
import uuid

import httpx
import pytest
from app.core.config import get_settings
from app.core.database import get_session_factory
from app.integrations.ai.embeddings import get_embedding_provider
from app.integrations.ai.llm import get_llm_provider
from app.modules.users.models import User
from sqlalchemy import delete


@pytest.mark.asyncio
async def test_tutor_rag_sse_and_learning_generator_end_to_end(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INGESTION_EXECUTION_MODE", "background")
    monkeypatch.setenv("AI_EMBEDDING_PROVIDER", "local_hash")
    monkeypatch.setenv("AI_LLM_PROVIDER", "local_grounded")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()
    get_llm_provider.cache_clear()

    email = f"tutor.{uuid.uuid4().hex[:8]}@neurolearn.dev"
    try:
        reg = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "Password123!", "full_name": "Tutor Student"},
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['tokens']['access_token']}"}

        ws = await client.post(
            "/api/v1/workspaces",
            headers=headers,
            json={"name": "Data Structures", "category": "computer_science", "color": "indigo"},
        )
        empty_ws = await client.post(
            "/api/v1/workspaces",
            headers=headers,
            json={"name": "Empty Space", "category": "general", "color": "slate"},
        )
        assert ws.status_code == 201 and empty_ws.status_code == 201
        ws_id = ws.json()["id"]
        empty_ws_id = empty_ws.json()["id"]

        # Ingest study material into primary workspace
        doc = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/text",
            headers=headers,
            json={
                "title": "Stack and Queue Notes",
                "content": (
                    "Stack is a linear data structure that follows Last-In First-Out (LIFO) order "
                    "where push and pop operate in O(1) constant time.\n\n"
                    "Queue is a linear data structure that follows First-In First-Out (FIFO) order "
                    "and is widely used for breadth-first search and task scheduling."
                ),
            },
        )
        assert doc.status_code == 201
        doc_id = doc.json()["id"]

        # 1. Create Tutor conversation and ask a grounded question (non-streaming)
        convo = await client.post(
            f"/api/v1/workspaces/{ws_id}/tutor/conversations",
            headers=headers,
            json={"title": "Stack Review", "tutor_mode": "step_by_step"},
        )
        assert convo.status_code == 201
        convo_id = convo.json()["id"]

        turn = await client.post(
            f"/api/v1/workspaces/{ws_id}/tutor/conversations/{convo_id}/messages",
            headers=headers,
            json={"content": "How does Stack ordering work?"},
        )
        assert turn.status_code == 200, turn.text
        turn_body = turn.json()
        assert "[S1]" in turn_body["assistant_message"]["content"]
        assert len(turn_body["assistant_message"]["citations"]) >= 1
        assert turn_body["assistant_message"]["citations"][0]["document_id"] == doc_id

        # 2. Stream a follow-up question over SSE and verify events + DB persistence
        async with client.stream(
            "POST",
            f"/api/v1/workspaces/{ws_id}/tutor/conversations/{convo_id}/stream",
            headers=headers,
            json={"content": "Compare Queue with Stack.", "tutor_mode": "compare"},
        ) as sse_resp:
            assert sse_resp.status_code == 200
            assert "text/event-stream" in sse_resp.headers["content-type"]
            sse_text = (await sse_resp.aread()).decode("utf-8")

        assert "event: citations" in sse_text
        assert "event: token" in sse_text
        assert "event: done" in sse_text

        detail = await client.get(
            f"/api/v1/workspaces/{ws_id}/tutor/conversations/{convo_id}",
            headers=headers,
        )
        assert detail.status_code == 200
        assert len(detail.json()["messages"]) == 4

        # 3. Empty workspace communicates lack of sources honestly (zero fabricated citations)
        empty_convo = await client.post(
            f"/api/v1/workspaces/{empty_ws_id}/tutor/conversations",
            headers=headers,
            json={"title": "Empty Check", "tutor_mode": "standard"},
        )
        empty_turn = await client.post(
            f"/api/v1/workspaces/{empty_ws_id}/tutor/conversations/{empty_convo.json()['id']}/messages",
            headers=headers,
            json={"content": "Explain Quantum Entanglement"},
        )
        assert empty_turn.status_code == 200
        assert empty_turn.json()["assistant_message"]["citations"] == []
        assert "could not find supporting evidence" in (
            empty_turn.json()["assistant_message"]["content"].lower()
        )

        # 4. Generate Summary, Flashcards, and Quiz materials grounded in workspace sources
        summary = await client.post(
            f"/api/v1/workspaces/{ws_id}/generations",
            headers=headers,
            json={"material_type": "summary", "focus_topic": "Linear Structures"},
        )
        assert summary.status_code == 201, summary.text
        sum_id = summary.json()["id"]
        assert summary.json()["source_document_ids"] == [doc_id]
        assert len(summary.json()["citations"]) >= 1

        flashcards = await client.post(
            f"/api/v1/workspaces/{ws_id}/generations",
            headers=headers,
            json={"material_type": "flashcards", "item_count": 4},
        )
        assert flashcards.status_code == 201
        assert len(flashcards.json()["structured_data"]["cards"]) >= 2

        quiz = await client.post(
            f"/api/v1/workspaces/{ws_id}/generations",
            headers=headers,
            json={"material_type": "quiz", "item_count": 3},
        )
        assert quiz.status_code == 201
        assert len(quiz.json()["structured_data"]["questions"]) >= 1

        # 5. Generated material is editable and persisted
        edited = await client.patch(
            f"/api/v1/workspaces/{ws_id}/generations/materials/{sum_id}",
            headers=headers,
            json={
                "title": "Edited Linear Structures Summary",
                "content_markdown": "# Edited\n\nCustom learner notes added.",
            },
        )
        assert edited.status_code == 200
        assert edited.json()["title"] == "Edited Linear Structures Summary"

        # 6. Generating inside an empty workspace cleanly returns 400
        no_src = await client.post(
            f"/api/v1/workspaces/{empty_ws_id}/generations",
            headers=headers,
            json={"material_type": "summary"},
        )
        assert no_src.status_code == 400
        assert no_src.json()["error"]["code"] == "NO_INDEXED_SOURCES"
    finally:
        os.environ.pop("INGESTION_EXECUTION_MODE", None)
        os.environ.pop("AI_EMBEDDING_PROVIDER", None)
        os.environ.pop("AI_LLM_PROVIDER", None)
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
        get_llm_provider.cache_clear()
        session_factory = get_session_factory()
        async with session_factory() as db:
            await db.execute(delete(User).where(User.email == email))
            await db.commit()

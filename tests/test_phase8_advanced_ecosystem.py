"""Phase 8 tests: Sandbox security, Notes/Collab RBAC, Exam Intelligence, Studio, Admin."""

import uuid

import pytest
from app.core.config import get_settings
from app.integrations.ai.embeddings import get_embedding_provider
from app.integrations.sandbox.runner import run_python_in_sandbox
from httpx import AsyncClient


def test_coding_sandbox_isolation_security_and_timeout() -> None:
    tests = [
        {"name": "add_pos", "function": "solve", "args": [2, 3], "expected": 5},
        {"name": "add_neg", "function": "solve", "args": [-1, 4], "expected": 3},
    ]

    # 1. Valid user code passes inside isolated child process
    ok = run_python_in_sandbox(code="def solve(a, b):\n    return a + b\n", test_cases=tests)
    assert ok.status == "passed"
    assert ok.passed_tests == 2
    assert ok.total_tests == 2

    # 2. Dangerous import is blocked statically before spawning process
    blocked_import = run_python_in_sandbox(
        code="import os\ndef solve(a, b):\n    return os.getcwd()\n",
        test_cases=tests,
    )
    assert blocked_import.status == "blocked"
    assert "blocked" in blocked_import.stderr.lower()

    # 3. Dunder attribute sandbox escape is blocked
    blocked_dunder = run_python_in_sandbox(
        code="def solve(a, b):\n    return ().__class__.__bases__[0].__subclasses__()\n",
        test_cases=tests,
    )
    assert blocked_dunder.status == "blocked"

    # 4. File access builtin is blocked
    blocked_open = run_python_in_sandbox(
        code="def solve(a, b):\n    return open('/etc/passwd').read()\n",
        test_cases=tests,
    )
    assert blocked_open.status == "blocked"

    # 5. Infinite loop terminates cleanly on wall-clock timeout
    timed_out = run_python_in_sandbox(
        code="def solve(a, b):\n    while True:\n        pass\n",
        test_cases=[tests[0]],
    )
    assert timed_out.status == "timeout"


@pytest.mark.asyncio
async def test_phase8_advanced_ecosystem_end_to_end(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INGESTION_EXECUTION_MODE", "background")
    monkeypatch.setenv("AI_EMBEDDING_PROVIDER", "local_hash")
    monkeypatch.setenv("AI_LLM_PROVIDER", "local_grounded")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()

    suffix = uuid.uuid4().hex[:8]
    owner_email = f"p8owner.{suffix}@neurolearn.dev"
    viewer_email = f"p8viewer.{suffix}@neurolearn.dev"

    # Register Owner & Collaborator (Viewer)
    owner_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": owner_email,
            "password": "StrongPassword123!",
            "full_name": "Phase 8 Owner",
        },
    )
    assert owner_reg.status_code == 201
    owner_headers = {"Authorization": f"Bearer {owner_reg.json()['tokens']['access_token']}"}

    viewer_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": viewer_email,
            "password": "StrongPassword123!",
            "full_name": "Phase 8 Viewer",
        },
    )
    assert viewer_reg.status_code == 201
    viewer_headers = {"Authorization": f"Bearer {viewer_reg.json()['tokens']['access_token']}"}

    # Create workspace & invite viewer (Collaboration RBAC)
    ws_res = await client.post(
        "/api/v1/workspaces",
        json={"name": "Algorithms Mastery Lab", "category": "computer_science"},
        headers=owner_headers,
    )
    assert ws_res.status_code == 201
    ws_id = ws_res.json()["id"]

    add_mem = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": viewer_email, "role": "viewer"},
        headers=owner_headers,
    )
    assert add_mem.status_code == 201

    # Upload a manual document so Knowledge Graph & Concepts exist
    doc_res = await client.post(
        f"/api/v1/workspaces/{ws_id}/documents/text",
        json={
            "title": "Stacks and Queues Foundations",
            "content": (
                "Stack Data Structure is a Last-In First-Out (LIFO) linear data structure "
                "supporting push and pop operations in O(1) time. Stacks are used for balanced "
                "brackets and function call frames.\n\n"
                "Queue Data Structure is a First-In First-Out (FIFO) linear data structure "
                "supporting enqueue at the rear and dequeue at the front in O(1) time. Queues "
                "power breadth-first search and job scheduling."
            ),
        },
        headers=owner_headers,
    )
    assert doc_res.status_code == 201

    # ------------------------------------------------------------------
    # 1. Collaborative Notes & Tagging + RBAC Enforcement
    # ------------------------------------------------------------------
    note_create = await client.post(
        f"/api/v1/notes/workspaces/{ws_id}",
        json={
            "title": "LIFO vs FIFO Cheat Sheet",
            "content_markdown": "## Key Rule\nStack = LIFO, Queue = FIFO.",
            "tags": ["Data-Structures", "exam-prep"],
            "is_pinned": True,
        },
        headers=owner_headers,
    )
    assert note_create.status_code == 201
    note_id = note_create.json()["id"]
    assert note_create.json()["tags"] == ["data-structures", "exam-prep"]

    # Viewer can read notes, but CANNOT create notes (403)
    viewer_list_notes = await client.get(
        f"/api/v1/notes/workspaces/{ws_id}?tag=exam-prep",
        headers=viewer_headers,
    )
    assert viewer_list_notes.status_code == 200
    assert len(viewer_list_notes.json()) == 1

    viewer_create_denied = await client.post(
        f"/api/v1/notes/workspaces/{ws_id}",
        json={"title": "Unauthorized Edit", "content_markdown": "nope"},
        headers=viewer_headers,
    )
    assert viewer_create_denied.status_code == 403

    note_patch = await client.patch(
        f"/api/v1/notes/{note_id}",
        json={"title": "LIFO vs FIFO Final Sheet", "tags": ["final"]},
        headers=owner_headers,
    )
    assert note_patch.status_code == 200
    assert note_patch.json()["tags"] == ["final"]

    # ------------------------------------------------------------------
    # 2. Exam Intelligence (Blueprint -> Timed Session -> Submit -> 409)
    # ------------------------------------------------------------------
    bp_res = await client.post(
        f"/api/v1/exams/workspaces/{ws_id}/blueprints",
        json={
            "title": "Midterm Structures Exam",
            "duration_minutes": 20,
            "passing_score": 60.0,
            "question_count": 3,
        },
        headers=owner_headers,
    )
    assert bp_res.status_code == 201
    bp_id = bp_res.json()["id"]

    start_res = await client.post(
        f"/api/v1/exams/blueprints/{bp_id}/start",
        headers=owner_headers,
    )
    assert start_res.status_code == 201
    exam_start = start_res.json()
    session_id = exam_start["session_id"]
    assert len(exam_start["questions"]) >= 1

    answers = [
        {
            "question_id": q["id"],
            "submitted_answer": (
                q["options"][0] if q["options"] else "Stack uses LIFO and Queue uses FIFO"
            ),
        }
        for q in exam_start["questions"]
    ]
    submit_res = await client.post(
        f"/api/v1/exams/sessions/{session_id}/submit",
        json={"answers": answers, "time_spent_seconds": 120},
        headers=owner_headers,
    )
    assert submit_res.status_code == 200
    exam_result = submit_res.json()
    assert 0.0 <= exam_result["readiness_score"] <= 100.0
    assert len(exam_result["topic_breakdown"]) >= 1
    assert len(exam_result["recommendations"]) >= 1

    # Submitting again must return 409 Conflict (immutability)
    dup_submit = await client.post(
        f"/api/v1/exams/sessions/{session_id}/submit",
        json={"answers": answers, "time_spent_seconds": 125},
        headers=owner_headers,
    )
    assert dup_submit.status_code == 409

    # ------------------------------------------------------------------
    # 3. AI Interactive Board (Sync from Knowledge Graph + Edit)
    # ------------------------------------------------------------------
    board_res = await client.post(
        f"/api/v1/studio/workspaces/{ws_id}/boards/from-knowledge?title=CS+Concept+Board",
        headers=owner_headers,
    )
    assert board_res.status_code == 201
    board = board_res.json()
    assert len(board["nodes"]) >= 1

    updated_nodes = [
        *board["nodes"],
        {
            "id": "sticky-1",
            "label": "Remember O(1) push/pop",
            "node_type": "sticky",
            "x": 120,
            "y": 90,
            "notes": "Key interview detail",
        },
    ]
    board_patch = await client.patch(
        f"/api/v1/studio/boards/{board['id']}",
        json={"nodes": updated_nodes},
        headers=owner_headers,
    )
    assert board_patch.status_code == 200
    assert len(board_patch.json()["nodes"]) == len(updated_nodes)

    # ------------------------------------------------------------------
    # 4. AI Debate & Critical Thinking (RAG-grounded + Rubric)
    # ------------------------------------------------------------------
    debate_res = await client.post(
        f"/api/v1/studio/workspaces/{ws_id}/debates",
        json={
            "topic": "Stacks vs Queues",
            "proposition": "Stacks are more versatile than queues for recursive algorithms.",
            "user_stance": "for",
        },
        headers=owner_headers,
    )
    assert debate_res.status_code == 201
    debate_id = debate_res.json()["id"]
    assert len(debate_res.json()["turns"]) == 1

    turn_res = await client.post(
        f"/api/v1/studio/debates/{debate_id}/turns",
        json={
            "argument": (
                "Because a Stack uses Last-In First-Out (LIFO) ordering in O(1) time, "
                "it naturally mirrors function call frames and balanced brackets; "
                "however, a Queue is better for breadth-first search."
            )
        },
        headers=owner_headers,
    )
    assert turn_res.status_code == 200
    assert len(turn_res.json()["turns"]) == 3
    assert turn_res.json()["rubric_scores"]["overall"] > 0

    finish_res = await client.post(
        f"/api/v1/studio/debates/{debate_id}/finish",
        headers=owner_headers,
    )
    assert finish_res.status_code == 200
    assert finish_res.json()["status"] == "completed"
    assert finish_res.json()["summary_feedback"]

    # ------------------------------------------------------------------
    # 5. AI Voice Tutor & 2-Host Audio Podcast
    # ------------------------------------------------------------------
    voice_res = await client.post(
        f"/api/v1/studio/workspaces/{ws_id}/voice-turn",
        json={"transcript": "Explain the difference between a Stack and a Queue."},
        headers=owner_headers,
    )
    assert voice_res.status_code == 201
    assert voice_res.json()["mode"] == "voice_tutor"
    assert len(voice_res.json()["transcript_segments"]) == 2
    assert voice_res.json()["speech_capability"]["browser_web_speech_recommended"] is True

    pod_res = await client.post(
        f"/api/v1/studio/workspaces/{ws_id}/podcast",
        json={"title": "Data Structures Deep Dive", "focus_topic": "Stack and Queue"},
        headers=owner_headers,
    )
    assert pod_res.status_code == 201
    assert pod_res.json()["mode"] == "podcast"
    assert len(pod_res.json()["transcript_segments"]) >= 3
    assert pod_res.json()["duration_seconds"] > 0

    # ------------------------------------------------------------------
    # 6. Interactive Coding Lab (Isolated Sandbox + Mastery Evidence)
    # ------------------------------------------------------------------
    chal_res = await client.post(
        f"/api/v1/studio/workspaces/{ws_id}/coding/challenges/generate",
        json={"topic": "Stack", "difficulty": "easy"},
        headers=owner_headers,
    )
    assert chal_res.status_code == 201
    chal_id = chal_res.json()["id"]

    # Malicious submission must be blocked by sandbox policy
    bad_sub = await client.post(
        f"/api/v1/studio/coding/challenges/{chal_id}/submit",
        json={"code": "import subprocess\ndef solve(text):\n    return True\n"},
        headers=owner_headers,
    )
    assert bad_sub.status_code == 201
    assert bad_sub.json()["status"] == "blocked"

    # Valid balanced-brackets stack solution must pass all tests
    valid_code = (
        "def solve(text: str) -> bool:\n"
        "    stack = []\n"
        "    pairs = {')': '(', ']': '[', '}': '{'}\n"
        "    for ch in text:\n"
        "        if ch in '([{':\n"
        "            stack.append(ch)\n"
        "        elif ch in pairs:\n"
        "            if not stack or stack.pop() != pairs[ch]:\n"
        "                return False\n"
        "    return len(stack) == 0\n"
    )
    good_sub = await client.post(
        f"/api/v1/studio/coding/challenges/{chal_id}/submit",
        json={"code": valid_code},
        headers=owner_headers,
    )
    assert good_sub.status_code == 201
    assert good_sub.json()["status"] == "passed"
    assert good_sub.json()["passed_tests"] == good_sub.json()["total_tests"]

    # ------------------------------------------------------------------
    # 7. Administration, Evaluations & Audit Logs
    # ------------------------------------------------------------------
    eval_rag = await client.post(
        f"/api/v1/admin/workspaces/{ws_id}/evaluations/run",
        json={"eval_type": "rag_groundedness", "notes": "Phase 8 verification run"},
        headers=owner_headers,
    )
    assert eval_rag.status_code == 201
    assert eval_rag.json()["metrics"]["total_chunks"] >= 1
    assert eval_rag.json()["metrics"]["embedding_coverage_pct"] == 100.0

    overview_res = await client.get(
        f"/api/v1/admin/workspaces/{ws_id}/overview",
        headers=owner_headers,
    )
    assert overview_res.status_code == 200
    ov = overview_res.json()
    assert ov["providers"]["sandbox_provider"] == "subprocess_isolated"
    assert len(ov["recent_evaluations"]) >= 1
    assert len(ov["recent_audit_logs"]) >= 3

    # Viewer cannot view admin audit logs (owner only -> 403)
    viewer_audit_denied = await client.get(
        f"/api/v1/admin/workspaces/{ws_id}/audit-logs",
        headers=viewer_headers,
    )
    assert viewer_audit_denied.status_code == 403

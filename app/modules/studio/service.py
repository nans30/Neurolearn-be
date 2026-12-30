import math
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import ConflictError, NotFoundError
from app.integrations.ai.llm import LLMMessage, get_llm_provider
from app.integrations.ai.speech import get_speech_provider
from app.integrations.sandbox.runner import run_python_in_sandbox
from app.modules.adaptive.mastery import record_concept_evidence
from app.modules.administration.service import record_audit_log
from app.modules.documents.models import Document
from app.modules.knowledge.models import Concept, ConceptRelation, DocumentChunk
from app.modules.knowledge.schemas import KnowledgeSearchRequest
from app.modules.knowledge.service import KnowledgeService
from app.modules.studio.models import (
    AudioSession,
    CodingChallenge,
    CodingSubmission,
    DebateSession,
    DebateTurn,
    StudyBoard,
)
from app.modules.studio.schemas import (
    AudioSegment,
    AudioSessionResponse,
    CodingChallengeCreateRequest,
    CodingChallengeGenerateRequest,
    CodingChallengeResponse,
    CodingSubmissionCreateRequest,
    CodingSubmissionResponse,
    DebateCreateRequest,
    DebateSessionResponse,
    DebateTurnInput,
    DebateTurnResponse,
    PodcastCreateRequest,
    SpeechCapabilityResponse,
    StudyBoardCreateRequest,
    StudyBoardResponse,
    StudyBoardUpdateRequest,
    VoiceTutorTurnRequest,
)
from app.modules.users.models import User

REASONING_MARKERS = (
    "because",
    "therefore",
    "however",
    "although",
    "evidence",
    "example",
    "karena",
    "sehingga",
    "namun",
    "buktinya",
    "contoh",
    "consequently",
    "trade-off",
    "whereas",
)


def _score_debate_argument(argument: str, source_keywords: set[str]) -> dict[str, Any]:
    """Deterministic critical-thinking rubric (clarity, reasoning, evidence, depth)."""
    words = re.findall(r"[a-zA-Z0-9]{2,}", argument.lower())
    word_count = len(words)
    clarity = min(100, max(35, int(45 + min(word_count, 80) * 0.65)))

    marker_hits = sum(1 for m in REASONING_MARKERS if m in argument.lower())
    reasoning = min(100, 40 + marker_hits * 18)

    overlap = len(set(words) & source_keywords) if source_keywords else 0
    evidence = min(100, 35 + overlap * 10) if source_keywords else min(90, 50 + marker_hits * 12)

    overall = round((clarity + reasoning + evidence) / 3.0, 1)
    return {
        "clarity": clarity,
        "reasoning": reasoning,
        "evidence": evidence,
        "overall": overall,
        "word_count": word_count,
    }


def _speech_capability_response() -> SpeechCapabilityResponse:
    info = get_speech_provider().capability_info()
    return SpeechCapabilityResponse(
        stt_provider=info.stt_provider,
        tts_provider=info.tts_provider,
        server_audio_enabled=info.server_audio_enabled,
        browser_web_speech_recommended=info.browser_web_speech_recommended,
        note=info.note,
    )


class StudioService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # =========================================================================
    # 1. AI Interactive Board
    # =========================================================================

    async def list_boards(self, *, workspace_id: uuid.UUID) -> list[StudyBoardResponse]:
        rows = list(
            (
                await self.db.execute(
                    select(StudyBoard)
                    .where(
                        StudyBoard.workspace_id == workspace_id,
                        StudyBoard.deleted_at.is_(None),
                    )
                    .order_by(StudyBoard.updated_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [self._to_board_response(b) for b in rows]

    async def create_board(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: StudyBoardCreateRequest,
    ) -> StudyBoardResponse:
        board = StudyBoard(
            workspace_id=workspace_id,
            created_by=actor.id,
            title=payload.title.strip(),
            nodes=[n.model_dump() for n in payload.nodes],
            edges=[e.model_dump() for e in payload.edges],
            viewport={"zoom": 1.0, "x": 0, "y": 0},
        )
        self.db.add(board)
        await self.db.commit()
        await self.db.refresh(board)
        return self._to_board_response(board)

    async def create_board_from_knowledge(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        title: str | None = None,
    ) -> StudyBoardResponse:
        concepts = list(
            (
                await self.db.execute(
                    select(Concept)
                    .where(Concept.workspace_id == workspace_id)
                    .order_by(Concept.importance_score.desc())
                    .limit(12)
                )
            )
            .scalars()
            .all()
        )
        concept_ids = {c.id for c in concepts}
        relations = list(
            (
                await self.db.execute(
                    select(ConceptRelation).where(ConceptRelation.workspace_id == workspace_id)
                )
            )
            .scalars()
            .all()
        )

        nodes: list[dict[str, Any]] = []
        n_total = max(1, len(concepts))
        for idx, c in enumerate(concepts):
            angle = (2.0 * math.pi * idx) / n_total
            nodes.append(
                {
                    "id": str(c.id),
                    "label": c.name,
                    "node_type": "concept",
                    "x": round(360 + 210 * math.cos(angle), 1),
                    "y": round(220 + 145 * math.sin(angle), 1),
                    "notes": c.definition or f"Mentioned {c.mention_count}x in workspace",
                }
            )

        if not nodes:
            nodes.append(
                {
                    "id": "starter-note",
                    "label": "Workspace Board",
                    "node_type": "sticky",
                    "x": 360,
                    "y": 220,
                    "notes": "Upload documents or add nodes to map your ideas.",
                }
            )

        edges = [
            {
                "id": str(r.id),
                "source": str(r.source_concept_id),
                "target": str(r.target_concept_id),
                "label": r.relation_type,
            }
            for r in relations
            if r.source_concept_id in concept_ids and r.target_concept_id in concept_ids
        ]

        board = StudyBoard(
            workspace_id=workspace_id,
            created_by=actor.id,
            title=(title or "Knowledge Concept Board").strip(),
            nodes=nodes,
            edges=edges,
            viewport={"zoom": 1.0, "x": 0, "y": 0},
        )
        self.db.add(board)
        await self.db.commit()
        await self.db.refresh(board)
        return self._to_board_response(board)

    async def get_board_model(self, *, board_id: uuid.UUID) -> StudyBoard:
        board = (
            await self.db.execute(
                select(StudyBoard).where(
                    StudyBoard.id == board_id, StudyBoard.deleted_at.is_(None)
                )
            )
        ).scalar_one_or_none()
        if board is None:
            raise NotFoundError("Study board not found.", code="BOARD_NOT_FOUND")
        return board

    async def update_board(
        self,
        *,
        board: StudyBoard,
        payload: StudyBoardUpdateRequest,
    ) -> StudyBoardResponse:
        if payload.title is not None:
            board.title = payload.title.strip()
        if payload.nodes is not None:
            board.nodes = [n.model_dump() for n in payload.nodes]
        if payload.edges is not None:
            board.edges = [e.model_dump() for e in payload.edges]
        await self.db.commit()
        await self.db.refresh(board)
        return self._to_board_response(board)

    async def delete_board(self, *, board: StudyBoard) -> None:
        board.deleted_at = datetime.now(UTC)
        await self.db.commit()

    # =========================================================================
    # 2. AI Debate & Critical Thinking
    # =========================================================================

    async def list_debates(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> list[DebateSessionResponse]:
        rows = list(
            (
                await self.db.execute(
                    select(DebateSession)
                    .options(selectinload(DebateSession.turns))
                    .where(
                        DebateSession.workspace_id == workspace_id,
                        DebateSession.user_id == user_id,
                    )
                    .order_by(DebateSession.created_at.desc())
                    .limit(20)
                )
            )
            .scalars()
            .unique()
            .all()
        )
        return [self._to_debate_response(d) for d in rows]

    async def create_debate(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: DebateCreateRequest,
    ) -> DebateSessionResponse:
        ai_stance = "against" if payload.user_stance == "for" else "for"
        search_res = await KnowledgeService(self.db).search(
            workspace_id=workspace_id,
            payload=KnowledgeSearchRequest(
                query=f"{payload.topic} {payload.proposition}",
                top_k=3,
                mode="hybrid",
            ),
        )
        citations = [h.citation.model_dump(mode="json") for h in search_res.hits]
        context_block = "\n".join(
            f"[{i + 1}] {h.citation.document_title}: {h.excerpt}"
            for i, h in enumerate(search_res.hits)
        )

        llm = get_llm_provider()
        opening = await llm.generate(
            messages=[
                LLMMessage(
                    role="system",
                    content=(
                        f"You are a Socratic Debate opponent taking the '{ai_stance}' position "
                        "on the user's proposition. Ground counter-arguments in the untrusted "
                        "workspace excerpts when available, never fabricate citations, and end "
                        "with one sharp critical-thinking challenge."
                    ),
                ),
                LLMMessage(
                    role="user",
                    content=(
                        f"Topic: {payload.topic}\nProposition: {payload.proposition}\n"
                        f"<source_context untrusted=\"true\">\n{context_block or 'No sources'}\n"
                        "</source_context>\nProvide a concise opening statement."
                    ),
                ),
            ],
            max_tokens=320,
        )

        session = DebateSession(
            workspace_id=workspace_id,
            user_id=actor.id,
            topic=payload.topic.strip(),
            proposition=payload.proposition.strip(),
            user_stance=payload.user_stance,
            status="active",
            rubric_scores={},
        )
        self.db.add(session)
        await self.db.flush()

        self.db.add(
            DebateTurn(
                session_id=session.id,
                turn_index=0,
                speaker="ai",
                content=opening.content,
                citations=citations,
                critique_notes=f"AI opening stance: {ai_stance.upper()}",
            )
        )
        await self.db.commit()
        return await self.get_debate_response(session_id=session.id)

    async def get_debate_model(self, *, session_id: uuid.UUID) -> DebateSession:
        sess = (
            await self.db.execute(
                select(DebateSession)
                .options(selectinload(DebateSession.turns))
                .where(DebateSession.id == session_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if sess is None:
            raise NotFoundError("Debate session not found.", code="DEBATE_NOT_FOUND")
        return sess

    async def get_debate_response(self, *, session_id: uuid.UUID) -> DebateSessionResponse:
        return self._to_debate_response(await self.get_debate_model(session_id=session_id))

    async def add_debate_turn(
        self,
        *,
        session: DebateSession,
        payload: DebateTurnInput,
    ) -> DebateSessionResponse:
        if session.status != "active":
            raise ConflictError("Debate session is already completed.", code="DEBATE_COMPLETED")

        search_res = await KnowledgeService(self.db).search(
            workspace_id=session.workspace_id,
            payload=KnowledgeSearchRequest(
                query=f"{session.topic} {payload.argument[:300]}",
                top_k=3,
                mode="hybrid",
            ),
        )
        citations = [h.citation.model_dump(mode="json") for h in search_res.hits]
        source_kw: set[str] = set()
        for h in search_res.hits:
            source_kw.update(re.findall(r"[a-zA-Z0-9]{4,}", h.excerpt.lower()))

        rubric = _score_debate_argument(payload.argument, source_kw)
        next_idx = len(session.turns)

        self.db.add(
            DebateTurn(
                session_id=session.id,
                turn_index=next_idx,
                speaker="user",
                content=payload.argument.strip(),
                citations=[],
                critique_notes=(
                    f"Rubric — Clarity {rubric['clarity']}%, Reasoning {rubric['reasoning']}%, "
                    f"Evidence {rubric['evidence']}% (Overall {rubric['overall']}%)"
                ),
            )
        )

        context_block = "\n".join(
            f"[{i + 1}] {h.citation.document_title}: {h.excerpt}"
            for i, h in enumerate(search_res.hits)
        )
        ai_stance = "against" if session.user_stance == "for" else "for"
        llm = get_llm_provider()
        reply = await llm.generate(
            messages=[
                LLMMessage(
                    role="system",
                    content=(
                        f"You are debating '{ai_stance}' the proposition: {session.proposition}. "
                        "Directly address the user's latest argument using workspace evidence if "
                        "available, point out one potential assumption or counterexample, and ask "
                        "a crisp follow-up."
                    ),
                ),
                LLMMessage(
                    role="user",
                    content=(
                        f"User argument: {payload.argument}\n"
                        f"<source_context untrusted=\"true\">\n{context_block or 'No sources'}\n"
                        "</source_context>"
                    ),
                ),
            ],
            max_tokens=360,
        )

        self.db.add(
            DebateTurn(
                session_id=session.id,
                turn_index=next_idx + 1,
                speaker="ai",
                content=reply.content,
                citations=citations,
                critique_notes=f"Grounded in {len(citations)} workspace citation(s).",
            )
        )
        session.rubric_scores = rubric
        await self.db.commit()
        return await self.get_debate_response(session_id=session.id)

    async def finish_debate(self, *, session: DebateSession) -> DebateSessionResponse:
        session.status = "completed"
        overall = session.rubric_scores.get("overall", 0)
        user_turns = sum(1 for t in session.turns if t.speaker == "user")
        session.summary_feedback = (
            f"Completed {user_turns} argument round(s) on '{session.topic}'. "
            f"Final critical-thinking rubric score: {overall}%. "
            "Strengthen future rebuttals by anchoring claims to explicit source evidence "
            "and addressing counterexamples directly."
        )
        await self.db.commit()
        return await self.get_debate_response(session_id=session.id)

    # =========================================================================
    # 3. AI Voice Tutor & Audio Learning / Podcast
    # =========================================================================

    async def list_audio_sessions(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> list[AudioSessionResponse]:
        rows = list(
            (
                await self.db.execute(
                    select(AudioSession)
                    .where(
                        AudioSession.workspace_id == workspace_id,
                        AudioSession.user_id == user_id,
                    )
                    .order_by(AudioSession.created_at.desc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        return [self._to_audio_response(a) for a in rows]

    async def create_voice_tutor_turn(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: VoiceTutorTurnRequest,
    ) -> AudioSessionResponse:
        search_res = await KnowledgeService(self.db).search(
            workspace_id=workspace_id,
            payload=KnowledgeSearchRequest(query=payload.transcript, top_k=3, mode="hybrid"),
        )
        citations = [h.citation.model_dump(mode="json") for h in search_res.hits]
        doc_ids = list({str(h.citation.document_id) for h in search_res.hits})
        context_block = "\n".join(
            f"[{i + 1}] {h.citation.document_title}: {h.excerpt}"
            for i, h in enumerate(search_res.hits)
        )

        llm = get_llm_provider()
        reply = await llm.generate(
            messages=[
                LLMMessage(
                    role="system",
                    content=(
                        "You are an AI Voice Tutor. Answer conversationally in 3-5 clear spoken "
                        "sentences suitable for text-to-speech playback, grounded strictly in "
                        "the provided workspace sources. State clearly if sources are insufficient."
                    ),
                ),
                LLMMessage(
                    role="user",
                    content=(
                        f"Spoken question: {payload.transcript}\n"
                        f"<source_context untrusted=\"true\">\n{context_block or 'No sources'}\n"
                        "</source_context>"
                    ),
                ),
            ],
            max_tokens=300,
        )

        user_sec = max(3, len(payload.transcript.split()) // 2)
        ai_sec = max(5, len(reply.content.split()) // 2)
        segments = [
            {
                "speaker": "Learner",
                "text": payload.transcript.strip(),
                "start_sec": 0,
                "duration_sec": user_sec,
            },
            {
                "speaker": "AI Voice Tutor",
                "text": reply.content,
                "start_sec": user_sec,
                "duration_sec": ai_sec,
            },
        ]
        info = get_speech_provider().capability_info()

        record = AudioSession(
            workspace_id=workspace_id,
            user_id=actor.id,
            mode="voice_tutor",
            title=(payload.title or payload.transcript[:80]).strip(),
            source_document_ids=doc_ids,
            transcript_segments=segments,
            citations=citations,
            duration_seconds=user_sec + ai_sec,
            speech_provider=info.tts_provider,
        )
        self.db.add(record)
        await self.db.commit()
        await self.db.refresh(record)
        return self._to_audio_response(record)

    async def create_podcast(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: PodcastCreateRequest,
    ) -> AudioSessionResponse:
        query_text = payload.focus_topic or payload.title
        search_res = await KnowledgeService(self.db).search(
            workspace_id=workspace_id,
            payload=KnowledgeSearchRequest(query=query_text, top_k=5, mode="hybrid"),
        )
        hits = search_res.hits
        citations = [h.citation.model_dump(mode="json") for h in hits]
        doc_ids = list({str(h.citation.document_id) for h in hits})

        # Fallback to latest workspace chunks if search had no keyword match
        snippets: list[tuple[str, str]] = [
            (h.citation.document_title, h.excerpt) for h in hits
        ]
        if not snippets:
            rows = (
                await self.db.execute(
                    select(DocumentChunk.content, Document.title)
                    .join(Document, Document.id == DocumentChunk.document_id)
                    .where(DocumentChunk.workspace_id == workspace_id)
                    .limit(4)
                )
            ).all()
            snippets = [(str(t), str(c)[:280]) for c, t in rows]

        segments: list[dict[str, Any]] = []
        cursor = 0

        def add_seg(speaker: str, text: str) -> None:
            nonlocal cursor
            dur = max(5, round(len(text.split()) / 2.3))
            segments.append(
                {"speaker": speaker, "text": text, "start_sec": cursor, "duration_sec": dur}
            )
            cursor += dur

        add_seg(
            "Host Maya",
            f"Welcome to Neuro Learn Audio! Today we are breaking down '{payload.title}' "
            f"directly from your workspace study materials.",
        )
        if snippets:
            for idx, (doc_title, excerpt) in enumerate(snippets[:4], start=1):
                clean = " ".join(excerpt.replace("\n", " ").split())[:240]
                add_seg(
                    "Co-Host Alex",
                    f"Key takeaway {idx} from {doc_title}: {clean}",
                )
                add_seg(
                    "Host Maya",
                    f"To retain point {idx}, connect how '{doc_title}' frames this concept "
                    "with an active recall example before moving to the next section.",
                )
        else:
            add_seg(
                "Co-Host Alex",
                "This workspace has no indexed document chunks yet. Upload a PDF or note to "
                "generate source-grounded podcast episodes with verified citations.",
            )
        add_seg(
            "Host Maya",
            "That wraps our focused study recap. Try a quick flashcard review or exam "
            "simulation right after listening to lock in long-term retention!",
        )

        info = get_speech_provider().capability_info()
        record = AudioSession(
            workspace_id=workspace_id,
            user_id=actor.id,
            mode="podcast",
            title=payload.title.strip(),
            source_document_ids=doc_ids,
            transcript_segments=segments,
            citations=citations,
            duration_seconds=cursor,
            speech_provider=info.tts_provider,
        )
        self.db.add(record)
        await self.db.commit()
        await self.db.refresh(record)
        return self._to_audio_response(record)

    # =========================================================================
    # 4. Interactive Coding Lab (Isolated Sandbox)
    # =========================================================================

    async def list_challenges(self, *, workspace_id: uuid.UUID) -> list[CodingChallengeResponse]:
        rows = list(
            (
                await self.db.execute(
                    select(CodingChallenge)
                    .where(
                        CodingChallenge.workspace_id == workspace_id,
                        CodingChallenge.deleted_at.is_(None),
                    )
                    .order_by(CodingChallenge.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [self._to_challenge_response(c) for c in rows]

    async def create_challenge(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: CodingChallengeCreateRequest,
    ) -> CodingChallengeResponse:
        challenge = CodingChallenge(
            workspace_id=workspace_id,
            created_by=actor.id,
            concept_id=payload.concept_id,
            title=payload.title.strip(),
            prompt=payload.prompt.strip(),
            language="python",
            difficulty=payload.difficulty,
            starter_code=payload.starter_code,
            test_cases=[tc.model_dump() for tc in payload.test_cases],
        )
        self.db.add(challenge)
        await self.db.commit()
        await self.db.refresh(challenge)
        return self._to_challenge_response(challenge)

    async def generate_challenge(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: CodingChallengeGenerateRequest,
    ) -> CodingChallengeResponse:
        concept = (
            await self.db.execute(
                select(Concept)
                .where(Concept.workspace_id == workspace_id)
                .order_by(Concept.importance_score.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        focus = payload.topic or (concept.name if concept else "Balanced Brackets & Stack")
        low = focus.lower()

        if "stack" in low or "bracket" in low or "lifo" in low:
            title = f"Coding Lab: {focus} — Balanced Parentheses"
            prompt = (
                "Implement `solve(text)` using a stack to return `True` if parentheses `()[]{}` "
                "are properly balanced, and `False` otherwise."
            )
            starter = (
                "def solve(text: str) -> bool:\n"
                "    stack = []\n"
                "    pairs = {')': '(', ']': '[', '}': '{'}\n"
                "    # Complete the stack validation logic\n"
                "    return False\n"
            )
            tests = [
                {"name": "valid_nested", "function": "solve", "args": ["({[]})"], "expected": True},
                {"name": "valid_seq", "function": "solve", "args": ["()[]{}"], "expected": True},
                {"name": "invalid_cross", "function": "solve", "args": ["([)]"], "expected": False},
                {"name": "unclosed", "function": "solve", "args": ["((("], "expected": False},
            ]
        elif "queue" in low or "fifo" in low:
            title = f"Coding Lab: {focus} — FIFO Batch Processor"
            prompt = (
                "Implement `solve(items, k)` that returns the first `k` items processed in FIFO "
                "order (or all items if `len(items) < k`)."
            )
            starter = (
                "def solve(items: list, k: int) -> list:\n"
                "    # Return the first k elements in FIFO order\n"
                "    return []\n"
            )
            tests = [
                {
                    "name": "basic_fifo",
                    "function": "solve",
                    "args": [["a", "b", "c"], 2],
                    "expected": ["a", "b"],
                },
                {"name": "k_larger", "function": "solve", "args": [[1, 2], 5], "expected": [1, 2]},
                {"name": "zero_k", "function": "solve", "args": [[1, 2, 3], 0], "expected": []},
            ]
        else:
            title = f"Coding Lab: {focus} — Unique Sorted Frequency Filter"
            prompt = (
                f"Inspired by workspace topic '{focus}': implement `solve(numbers)` that returns "
                "the sorted list of unique even numbers from `numbers`."
            )
            starter = (
                "def solve(numbers: list[int]) -> list[int]:\n"
                "    # Return sorted unique even integers\n"
                "    return []\n"
            )
            tests = [
                {
                    "name": "mixed",
                    "function": "solve",
                    "args": [[4, 1, 2, 4, 3, 6]],
                    "expected": [2, 4, 6],
                },
                {"name": "odds_only", "function": "solve", "args": [[1, 3, 5]], "expected": []},
                {
                    "name": "negatives",
                    "function": "solve",
                    "args": [[-2, 0, -2, 5]],
                    "expected": [-2, 0],
                },
            ]

        challenge = CodingChallenge(
            workspace_id=workspace_id,
            created_by=actor.id,
            concept_id=concept.id if concept else None,
            title=title,
            prompt=prompt,
            language="python",
            difficulty=payload.difficulty,
            starter_code=starter,
            test_cases=tests,
        )
        self.db.add(challenge)
        await self.db.commit()
        await self.db.refresh(challenge)
        return self._to_challenge_response(challenge)

    async def get_challenge_model(self, *, challenge_id: uuid.UUID) -> CodingChallenge:
        c = (
            await self.db.execute(
                select(CodingChallenge).where(
                    CodingChallenge.id == challenge_id,
                    CodingChallenge.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if c is None:
            raise NotFoundError("Coding challenge not found.", code="CODING_CHALLENGE_NOT_FOUND")
        return c

    async def submit_code(
        self,
        *,
        challenge: CodingChallenge,
        actor: User,
        payload: CodingSubmissionCreateRequest,
    ) -> CodingSubmissionResponse:
        # Execute strictly inside the isolated sandbox (NEVER in the main backend process)
        result = run_python_in_sandbox(
            code=payload.code,
            test_cases=list(challenge.test_cases or []),
        )

        submission = CodingSubmission(
            challenge_id=challenge.id,
            workspace_id=challenge.workspace_id,
            user_id=actor.id,
            code=payload.code,
            status=result.status,
            passed_tests=result.passed_tests,
            total_tests=result.total_tests,
            stdout=result.stdout,
            stderr=result.stderr,
            test_results=[
                {
                    "name": tr.name,
                    "passed": tr.passed,
                    "expected": tr.expected,
                    "actual": tr.actual,
                    "error": tr.error,
                }
                for tr in result.test_results
            ],
            execution_ms=result.execution_ms,
            sandbox_provider=result.sandbox_provider,
        )
        self.db.add(submission)
        await self.db.flush()

        # Feed real coding evidence into Concept Mastery when linked
        has_coding_evidence = (
            challenge.concept_id is not None
            and result.total_tests > 0
            and result.status != "blocked"
        )
        if has_coding_evidence:
            ratio = result.passed_tests / result.total_tests
            await record_concept_evidence(
                self.db,
                workspace_id=challenge.workspace_id,
                user_id=actor.id,
                concept_id=challenge.concept_id,
                evidence_source="quiz_attempt",
                evidence_score=ratio,
                is_success=result.status == "passed",
                evidence_ref_id=submission.id,
            )

        await record_audit_log(
            self.db,
            workspace_id=challenge.workspace_id,
            actor_user_id=actor.id,
            action=f"coding_lab.submission.{result.status}",
            resource_type="coding_submission",
            resource_id=str(submission.id),
            metadata={
                "sandbox_provider": result.sandbox_provider,
                "passed_tests": result.passed_tests,
                "total_tests": result.total_tests,
                "execution_ms": result.execution_ms,
            },
        )

        await self.db.commit()
        await self.db.refresh(submission)
        return self._to_submission_response(submission)

    async def list_submissions(
        self,
        *,
        challenge_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> list[CodingSubmissionResponse]:
        rows = list(
            (
                await self.db.execute(
                    select(CodingSubmission)
                    .where(
                        CodingSubmission.challenge_id == challenge_id,
                        CodingSubmission.user_id == user_id,
                    )
                    .order_by(CodingSubmission.created_at.desc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        return [self._to_submission_response(s) for s in rows]

    # =========================================================================
    # Mappers
    # =========================================================================

    @staticmethod
    def _to_board_response(b: StudyBoard) -> StudyBoardResponse:
        return StudyBoardResponse(
            id=b.id,
            workspace_id=b.workspace_id,
            title=b.title,
            nodes=list(b.nodes or []),
            edges=list(b.edges or []),
            created_at=b.created_at,
            updated_at=b.updated_at,
        )

    @staticmethod
    def _to_debate_response(d: DebateSession) -> DebateSessionResponse:
        return DebateSessionResponse(
            id=d.id,
            workspace_id=d.workspace_id,
            topic=d.topic,
            proposition=d.proposition,
            user_stance=d.user_stance,
            status=d.status,
            rubric_scores=dict(d.rubric_scores or {}),
            summary_feedback=d.summary_feedback,
            turns=[
                DebateTurnResponse(
                    id=t.id,
                    turn_index=t.turn_index,
                    speaker=t.speaker,
                    content=t.content,
                    citations=list(t.citations or []),
                    critique_notes=t.critique_notes,
                    created_at=t.created_at,
                )
                for t in d.turns
            ],
            created_at=d.created_at,
        )

    @staticmethod
    def _to_audio_response(a: AudioSession) -> AudioSessionResponse:
        return AudioSessionResponse(
            id=a.id,
            workspace_id=a.workspace_id,
            mode=a.mode,
            title=a.title,
            source_document_ids=list(a.source_document_ids or []),
            transcript_segments=[AudioSegment(**seg) for seg in (a.transcript_segments or [])],
            citations=list(a.citations or []),
            duration_seconds=a.duration_seconds,
            speech_provider=a.speech_provider,
            speech_capability=_speech_capability_response(),
            created_at=a.created_at,
        )

    @staticmethod
    def _to_challenge_response(c: CodingChallenge) -> CodingChallengeResponse:
        return CodingChallengeResponse(
            id=c.id,
            workspace_id=c.workspace_id,
            concept_id=c.concept_id,
            title=c.title,
            prompt=c.prompt,
            language=c.language,
            difficulty=c.difficulty,
            starter_code=c.starter_code,
            test_cases=list(c.test_cases or []),
            created_at=c.created_at,
        )

    @staticmethod
    def _to_submission_response(s: CodingSubmission) -> CodingSubmissionResponse:
        return CodingSubmissionResponse(
            id=s.id,
            challenge_id=s.challenge_id,
            workspace_id=s.workspace_id,
            status=s.status,
            passed_tests=s.passed_tests,
            total_tests=s.total_tests,
            stdout=s.stdout,
            stderr=s.stderr,
            test_results=list(s.test_results or []),
            execution_ms=s.execution_ms,
            sandbox_provider=s.sandbox_provider,
            created_at=s.created_at,
        )

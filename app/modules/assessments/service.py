import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import AppError
from app.modules.adaptive.mastery import record_concept_evidence
from app.modules.assessments.models import Answer, Question, Quiz, QuizAttempt
from app.modules.assessments.schemas import (
    AttemptResultResponse,
    AttemptStartResponse,
    AttemptSubmitRequest,
    GradedAnswerResponse,
    QuestionPublicResponse,
    QuizCreateRequest,
    QuizDetailResponse,
    QuizSummaryResponse,
)
from app.modules.assessments.scoring import score_question
from app.modules.knowledge.models import Concept
from app.modules.knowledge.service import KnowledgeService
from app.modules.users.models import User
from app.modules.workspaces.repository import WorkspaceRepository


class AssessmentService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create_quiz(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: QuizCreateRequest,
    ) -> QuizDetailResponse:
        ctx = await KnowledgeService(self.db).get_or_create_context(workspace_id)
        quiz = Quiz(
            workspace_id=workspace_id,
            created_by=actor.id,
            title=payload.title.strip(),
            description=payload.description.strip() if payload.description else None,
            time_limit_minutes=payload.time_limit_minutes,
            knowledge_context_version=ctx.version,
            source_document_ids=[],
        )
        self.db.add(quiz)
        await self.db.flush()

        created_questions: list[Question] = []

        if payload.auto_generate:
            concepts = list(
                (
                    await self.db.execute(
                        select(Concept)
                        .where(Concept.workspace_id == workspace_id)
                        .order_by(Concept.importance_score.desc(), Concept.mention_count.desc())
                        .limit(payload.question_count)
                    )
                )
                .scalars()
                .all()
            )
            if not concepts:
                raise AppError(
                    code="NO_CONCEPTS_AVAILABLE",
                    message=(
                        "Process at least one document in this workspace "
                        "before auto-generating a quiz."
                    ),
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            concept_names = [c.name for c in concepts]
            doc_ids: set[str] = set()
            for idx, concept in enumerate(concepts):
                if concept.document_id:
                    doc_ids.add(str(concept.document_id))

                if idx % 3 == 2:
                    # Mix in rubric-evaluated short answer
                    q = Question(
                        quiz_id=quiz.id,
                        workspace_id=workspace_id,
                        concept_id=concept.id,
                        order_index=idx,
                        question_type="short_answer",
                        prompt=(
                            f"In your own words, explain what '{concept.name}' means "
                            "based on your workspace notes."
                        ),
                        options=[],
                        correct_answer=concept.definition or concept.name,
                        rubric=concept.definition or concept.name,
                        explanation=concept.definition
                        or f"Grounded in concept '{concept.name}' from your workspace.",
                        source_citation={
                            "concept_id": str(concept.id),
                            "concept_name": concept.name,
                            "document_id": str(concept.document_id)
                            if concept.document_id
                            else None,
                        },
                        points=2.0,
                        difficulty=0.6,
                    )
                else:
                    distractors = [n for n in concept_names if n != concept.name][:3]
                    while len(distractors) < 3:
                        distractors.append(f"Alternative Concept {len(distractors) + 1}")
                    # Deterministic option ordering so correct answer isn't always index 0
                    options = [concept.name, *distractors]
                    shift = idx % len(options)
                    options = options[shift:] + options[:shift]
                    desc = (
                        concept.definition
                        if concept.definition
                        else (
                            f"a key concept referenced {concept.mention_count} "
                            "time(s) in your sources"
                        )
                    )
                    q = Question(
                        quiz_id=quiz.id,
                        workspace_id=workspace_id,
                        concept_id=concept.id,
                        order_index=idx,
                        question_type="multiple_choice",
                        prompt=f'Which concept corresponds to this description: "{desc[:180]}"?',
                        options=options,
                        correct_answer=concept.name,
                        explanation=concept.definition
                        or f"'{concept.name}' matches the concept extracted from your workspace.",
                        source_citation={
                            "concept_id": str(concept.id),
                            "concept_name": concept.name,
                            "document_id": str(concept.document_id)
                            if concept.document_id
                            else None,
                        },
                        points=1.0,
                        difficulty=0.5,
                    )
                self.db.add(q)
                created_questions.append(q)
            quiz.source_document_ids = sorted(doc_ids)
        else:
            if not payload.questions:
                raise AppError(
                    code="QUESTIONS_REQUIRED",
                    message="Provide at least one question or enable auto_generate.",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            for idx, item in enumerate(payload.questions):
                q = Question(
                    quiz_id=quiz.id,
                    workspace_id=workspace_id,
                    concept_id=item.concept_id,
                    order_index=idx,
                    question_type=item.question_type,
                    prompt=item.prompt.strip(),
                    options=item.options,
                    correct_answer=item.correct_answer,
                    rubric=item.rubric,
                    explanation=item.explanation,
                    source_citation={},
                    points=item.points,
                    difficulty=item.difficulty,
                )
                self.db.add(q)
                created_questions.append(q)

        await WorkspaceRepository(self.db).record_activity(
            workspace_id=workspace_id,
            actor_id=actor.id,
            action="quiz.created",
            summary=f"Created quiz '{quiz.title}' ({len(created_questions)} questions).",
            details={"quiz_id": str(quiz.id), "question_count": len(created_questions)},
        )
        await self.db.commit()
        await self.db.refresh(quiz)
        for q in created_questions:
            await self.db.refresh(q)

        return QuizDetailResponse(
            id=quiz.id,
            workspace_id=quiz.workspace_id,
            title=quiz.title,
            description=quiz.description,
            time_limit_minutes=quiz.time_limit_minutes,
            question_count=len(created_questions),
            knowledge_context_version=quiz.knowledge_context_version,
            created_at=quiz.created_at,
            questions=[QuestionPublicResponse.model_validate(q) for q in created_questions],
        )

    async def list_quizzes(self, workspace_id: uuid.UUID) -> list[QuizSummaryResponse]:
        quizzes = list(
            (
                await self.db.execute(
                    select(Quiz)
                    .where(Quiz.workspace_id == workspace_id, Quiz.deleted_at.is_(None))
                    .order_by(Quiz.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        results: list[QuizSummaryResponse] = []
        for quiz in quizzes:
            q_count = int(
                (
                    await self.db.execute(
                        select(func.count(Question.id)).where(Question.quiz_id == quiz.id)
                    )
                ).scalar()
                or 0
            )
            results.append(
                QuizSummaryResponse(
                    id=quiz.id,
                    workspace_id=quiz.workspace_id,
                    title=quiz.title,
                    description=quiz.description,
                    time_limit_minutes=quiz.time_limit_minutes,
                    question_count=q_count,
                    knowledge_context_version=quiz.knowledge_context_version,
                    created_at=quiz.created_at,
                )
            )
        return results

    async def _get_quiz(
        self,
        workspace_id: uuid.UUID,
        quiz_id: uuid.UUID,
        *,
        with_questions: bool = True,
    ) -> Quiz:
        stmt = select(Quiz).where(
            Quiz.id == quiz_id,
            Quiz.workspace_id == workspace_id,
            Quiz.deleted_at.is_(None),
        )
        if with_questions:
            stmt = stmt.options(selectinload(Quiz.questions))
        quiz = (await self.db.execute(stmt)).scalar_one_or_none()
        if quiz is None:
            raise AppError(
                code="QUIZ_NOT_FOUND",
                message="Quiz not found in this workspace.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        return quiz

    async def get_quiz_detail(
        self,
        *,
        workspace_id: uuid.UUID,
        quiz_id: uuid.UUID,
    ) -> QuizDetailResponse:
        quiz = await self._get_quiz(workspace_id, quiz_id, with_questions=True)
        return QuizDetailResponse(
            id=quiz.id,
            workspace_id=quiz.workspace_id,
            title=quiz.title,
            description=quiz.description,
            time_limit_minutes=quiz.time_limit_minutes,
            question_count=len(quiz.questions),
            knowledge_context_version=quiz.knowledge_context_version,
            created_at=quiz.created_at,
            questions=[QuestionPublicResponse.model_validate(q) for q in quiz.questions],
        )

    async def delete_quiz(self, *, workspace_id: uuid.UUID, quiz_id: uuid.UUID) -> None:
        quiz = await self._get_quiz(workspace_id, quiz_id, with_questions=False)
        quiz.deleted_at = datetime.now(UTC)
        await self.db.commit()

    async def start_attempt(
        self,
        *,
        workspace_id: uuid.UUID,
        quiz_id: uuid.UUID,
        user: User,
    ) -> AttemptStartResponse:
        quiz = await self._get_quiz(workspace_id, quiz_id, with_questions=True)
        total_possible = sum(q.points for q in quiz.questions)
        attempt = QuizAttempt(
            quiz_id=quiz.id,
            workspace_id=workspace_id,
            user_id=user.id,
            status="in_progress",
            started_at=datetime.now(UTC),
            score_possible=total_possible,
        )
        self.db.add(attempt)
        await self.db.commit()
        await self.db.refresh(attempt)
        return AttemptStartResponse.model_validate(attempt)

    async def submit_attempt(
        self,
        *,
        workspace_id: uuid.UUID,
        attempt_id: uuid.UUID,
        user: User,
        payload: AttemptSubmitRequest,
    ) -> AttemptResultResponse:
        attempt = (
            await self.db.execute(
                select(QuizAttempt).where(
                    QuizAttempt.id == attempt_id,
                    QuizAttempt.workspace_id == workspace_id,
                    QuizAttempt.user_id == user.id,
                )
            )
        ).scalar_one_or_none()
        if attempt is None:
            raise AppError(
                code="ATTEMPT_NOT_FOUND",
                message="Quiz attempt not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if attempt.status == "finalized":
            raise AppError(
                code="ATTEMPT_ALREADY_FINALIZED",
                message="Finalized quiz attempts cannot be modified.",
                status_code=status.HTTP_409_CONFLICT,
            )

        quiz = await self._get_quiz(workspace_id, attempt.quiz_id, with_questions=True)
        submitted_map = {item.question_id: item.answer for item in payload.answers}

        total_earned = 0.0
        total_possible = 0.0
        mastery_updates = 0
        graded_responses: list[GradedAnswerResponse] = []

        for question in quiz.questions:
            submitted_val = submitted_map.get(question.id)
            graded = score_question(
                question_type=question.question_type,
                correct_answer=question.correct_answer,
                submitted_answer=submitted_val,
                points=question.points,
                rubric=question.rubric,
                explanation=question.explanation,
            )
            total_earned += graded.points_earned
            total_possible += graded.points_possible

            answer_row = Answer(
                attempt_id=attempt.id,
                question_id=question.id,
                submitted_answer=submitted_val,
                is_correct=graded.is_correct,
                points_earned=graded.points_earned,
                points_possible=graded.points_possible,
                feedback=graded.feedback,
                grading_method=graded.grading_method,
            )
            self.db.add(answer_row)

            if question.concept_id is not None:
                ratio = (
                    graded.points_earned / graded.points_possible
                    if graded.points_possible > 0
                    else 0.0
                )
                await record_concept_evidence(
                    self.db,
                    workspace_id=workspace_id,
                    user_id=user.id,
                    concept_id=question.concept_id,
                    evidence_source="quiz_attempt",
                    evidence_score=ratio,
                    is_success=graded.is_correct,
                    evidence_ref_id=attempt.id,
                )
                mastery_updates += 1

            graded_responses.append(
                GradedAnswerResponse(
                    question_id=question.id,
                    prompt=question.prompt,
                    question_type=question.question_type,
                    submitted_answer=submitted_val,
                    correct_answer=question.correct_answer,
                    is_correct=graded.is_correct,
                    points_earned=graded.points_earned,
                    points_possible=graded.points_possible,
                    feedback=graded.feedback,
                    explanation=question.explanation,
                    grading_method=graded.grading_method,
                    concept_id=question.concept_id,
                    source_citation=question.source_citation,
                )
            )

        percentage = (
            round((total_earned / total_possible) * 100.0, 2) if total_possible > 0 else 0.0
        )
        now = datetime.now(UTC)
        attempt.status = "finalized"
        attempt.submitted_at = now
        attempt.score_earned = round(total_earned, 2)
        attempt.score_possible = round(total_possible, 2)
        attempt.percentage = percentage
        attempt.time_spent_seconds = payload.time_spent_seconds

        await WorkspaceRepository(self.db).record_activity(
            workspace_id=workspace_id,
            actor_id=user.id,
            action="quiz.completed",
            summary=f"Completed quiz '{quiz.title}' with score {percentage}%.",
            details={
                "quiz_id": str(quiz.id),
                "attempt_id": str(attempt.id),
                "percentage": percentage,
                "mastery_updates": mastery_updates,
            },
        )
        await self.db.commit()

        return AttemptResultResponse(
            id=attempt.id,
            quiz_id=attempt.quiz_id,
            workspace_id=attempt.workspace_id,
            status=attempt.status,
            started_at=attempt.started_at,
            submitted_at=attempt.submitted_at,
            score_earned=attempt.score_earned,
            score_possible=attempt.score_possible,
            percentage=attempt.percentage,
            time_spent_seconds=attempt.time_spent_seconds,
            mastery_updates=mastery_updates,
            answers=graded_responses,
        )

    async def list_attempts(
        self,
        *,
        workspace_id: uuid.UUID,
        quiz_id: uuid.UUID,
        user: User,
    ) -> list[AttemptResultResponse]:
        await self._get_quiz(workspace_id, quiz_id, with_questions=False)
        attempts = list(
            (
                await self.db.execute(
                    select(QuizAttempt)
                    .where(
                        QuizAttempt.quiz_id == quiz_id,
                        QuizAttempt.workspace_id == workspace_id,
                        QuizAttempt.user_id == user.id,
                    )
                    .order_by(QuizAttempt.created_at.desc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        return [
            AttemptResultResponse(
                id=a.id,
                quiz_id=a.quiz_id,
                workspace_id=a.workspace_id,
                status=a.status,
                started_at=a.started_at,
                submitted_at=a.submitted_at,
                score_earned=a.score_earned,
                score_possible=a.score_possible,
                percentage=a.percentage,
                time_spent_seconds=a.time_spent_seconds,
                answers=[],
            )
            for a in attempts
        ]

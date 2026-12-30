import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.modules.adaptive.mastery import record_concept_evidence
from app.modules.administration.service import record_audit_log
from app.modules.assessments.models import Question
from app.modules.assessments.schemas import QuizCreateRequest
from app.modules.assessments.scoring import score_question
from app.modules.assessments.service import AssessmentService
from app.modules.exams.models import ExamBlueprint, ExamResult, ExamSession
from app.modules.exams.schemas import (
    ExamBlueprintCreateRequest,
    ExamBlueprintResponse,
    ExamQuestionPublic,
    ExamResultResponse,
    ExamSessionStartResponse,
    ExamSessionSummaryResponse,
    ExamSubmitRequest,
    ExamTopicBreakdownItem,
)
from app.modules.knowledge.models import Concept
from app.modules.users.models import User


class ExamService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create_blueprint(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: ExamBlueprintCreateRequest,
    ) -> ExamBlueprintResponse:
        bp = ExamBlueprint(
            workspace_id=workspace_id,
            created_by=actor.id,
            title=payload.title.strip(),
            description=payload.description.strip() if payload.description else None,
            duration_minutes=payload.duration_minutes,
            passing_score=payload.passing_score,
            question_count=payload.question_count,
            topic_weights=payload.topic_weights,
            difficulty_distribution=payload.difficulty_distribution,
        )
        self.db.add(bp)
        await self.db.commit()
        await self.db.refresh(bp)
        return self._to_bp_response(bp)

    async def list_blueprints(self, *, workspace_id: uuid.UUID) -> list[ExamBlueprintResponse]:
        rows = list(
            (
                await self.db.execute(
                    select(ExamBlueprint)
                    .where(
                        ExamBlueprint.workspace_id == workspace_id,
                        ExamBlueprint.deleted_at.is_(None),
                    )
                    .order_by(ExamBlueprint.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [self._to_bp_response(b) for b in rows]

    async def get_blueprint_model(self, *, blueprint_id: uuid.UUID) -> ExamBlueprint:
        bp = (
            await self.db.execute(
                select(ExamBlueprint).where(
                    ExamBlueprint.id == blueprint_id,
                    ExamBlueprint.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if bp is None:
            raise NotFoundError("Exam blueprint not found.", code="EXAM_BLUEPRINT_NOT_FOUND")
        return bp

    async def start_session(
        self,
        *,
        blueprint: ExamBlueprint,
        actor: User,
    ) -> ExamSessionStartResponse:
        quiz_detail = await AssessmentService(self.db).create_quiz(
            workspace_id=blueprint.workspace_id,
            actor=actor,
            payload=QuizCreateRequest(
                title=f"Exam: {blueprint.title}",
                description=blueprint.description,
                time_limit_minutes=blueprint.duration_minutes,
                auto_generate=True,
                question_count=blueprint.question_count,
            ),
        )

        now = datetime.now(UTC)
        expires = now + timedelta(minutes=blueprint.duration_minutes)
        session = ExamSession(
            blueprint_id=blueprint.id,
            workspace_id=blueprint.workspace_id,
            user_id=actor.id,
            quiz_id=quiz_detail.id,
            status="in_progress",
            started_at=now,
            expires_at=expires,
        )
        self.db.add(session)
        await self.db.commit()
        await self.db.refresh(session)

        return ExamSessionStartResponse(
            session_id=session.id,
            blueprint_id=blueprint.id,
            workspace_id=blueprint.workspace_id,
            quiz_id=quiz_detail.id,
            title=blueprint.title,
            status=session.status,
            duration_minutes=blueprint.duration_minutes,
            passing_score=blueprint.passing_score,
            started_at=session.started_at,
            expires_at=session.expires_at,
            questions=[
                ExamQuestionPublic(
                    id=q.id,
                    order_index=q.order_index,
                    question_type=q.question_type,
                    prompt=q.prompt,
                    options=q.options,
                    points=q.points,
                    concept_id=q.concept_id,
                )
                for q in quiz_detail.questions
            ],
        )

    async def get_session_model(self, *, session_id: uuid.UUID) -> ExamSession:
        session = (
            await self.db.execute(select(ExamSession).where(ExamSession.id == session_id))
        ).scalar_one_or_none()
        if session is None:
            raise NotFoundError("Exam session not found.", code="EXAM_SESSION_NOT_FOUND")
        return session

    async def submit_session(
        self,
        *,
        session: ExamSession,
        actor: User,
        payload: ExamSubmitRequest,
    ) -> ExamResultResponse:
        if session.user_id != actor.id:
            raise AppError(
                code="EXAM_SESSION_FORBIDDEN",
                message="You can only submit your own exam session.",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        if session.status != "in_progress":
            raise ConflictError(
                "Exam session is already finalized and immutable.",
                code="EXAM_SESSION_FINALIZED",
            )

        blueprint = await self.get_blueprint_model(blueprint_id=session.blueprint_id)
        questions = list(
            (
                await self.db.execute(
                    select(Question)
                    .where(Question.quiz_id == session.quiz_id)
                    .order_by(Question.order_index.asc())
                )
            )
            .scalars()
            .all()
        )
        concept_ids = {q.concept_id for q in questions if q.concept_id}
        concept_names: dict[uuid.UUID, str] = {}
        if concept_ids:
            c_rows = (
                await self.db.execute(select(Concept).where(Concept.id.in_(concept_ids)))
            ).scalars()
            concept_names = {c.id: c.name for c in c_rows}

        submitted_map = {a.question_id: a.submitted_answer for a in payload.answers}

        earned = 0.0
        possible = 0.0
        topic_stats: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [correct, total]
        weak_concepts: list[str] = []

        for q in questions:
            possible += q.points
            graded = score_question(
                question_type=q.question_type,
                correct_answer=q.correct_answer,
                submitted_answer=submitted_map.get(q.id),
                points=q.points,
                rubric=q.rubric,
                explanation=q.explanation,
            )
            earned += graded.points_earned

            label = concept_names.get(q.concept_id, "General") if q.concept_id else "General"
            topic_stats[label][1] += 1
            if graded.is_correct:
                topic_stats[label][0] += 1
            elif label != "General" and label not in weak_concepts:
                weak_concepts.append(label)

            if q.concept_id is not None:
                ratio = graded.points_earned / q.points if q.points > 0 else 0.0
                await record_concept_evidence(
                    self.db,
                    workspace_id=session.workspace_id,
                    user_id=actor.id,
                    concept_id=q.concept_id,
                    evidence_source="quiz_attempt",
                    evidence_score=ratio,
                    is_success=graded.is_correct,
                    evidence_ref_id=session.id,
                )

        now = datetime.now(UTC)
        percentage = round((earned / possible) * 100.0, 1) if possible > 0 else 0.0
        passed = percentage >= blueprint.passing_score

        # Deterministic exam readiness combines accuracy (80%) + pacing efficiency (20%)
        max_secs = max(60, blueprint.duration_minutes * 60)
        spent = (
            payload.time_spent_seconds
            if payload.time_spent_seconds > 0
            else max(1, int((now - session.started_at).total_seconds()))
        )
        pacing_factor = (
            100.0 if spent <= max_secs else max(40.0, 100.0 - ((spent - max_secs) / 30.0))
        )
        readiness = round(min(100.0, max(0.0, 0.8 * percentage + 0.2 * pacing_factor)), 1)

        breakdown = [
            {
                "topic": topic,
                "correct": counts[0],
                "total": counts[1],
                "accuracy_pct": round((counts[0] / counts[1]) * 100.0, 1) if counts[1] else 0.0,
            }
            for topic, counts in sorted(topic_stats.items())
        ]

        recs: list[str] = []
        if weak_concepts:
            weak_preview = ", ".join(weak_concepts[:4])
            recs.append(
                f"Prioritize reviewing weak concepts before retaking: {weak_preview}."
            )
        if not passed:
            recs.append(
                f"Score {percentage}% is below passing threshold ({blueprint.passing_score}%). "
                "Generate targeted flashcards and retake after spacing review."
            )
        else:
            recs.append(
                f"Passed with {percentage}% (readiness {readiness}%). "
                "Maintain retention with spaced flashcards."
            )

        session.status = "timed_out" if now > session.expires_at else "completed"
        session.submitted_at = now
        session.time_spent_seconds = spent

        result = ExamResult(
            exam_session_id=session.id,
            workspace_id=session.workspace_id,
            user_id=actor.id,
            score_earned=round(earned, 2),
            score_possible=round(possible, 2),
            percentage=percentage,
            passed=passed,
            readiness_score=readiness,
            topic_breakdown=breakdown,
            weak_concepts=weak_concepts,
            recommendations=recs,
        )
        self.db.add(result)

        await record_audit_log(
            self.db,
            workspace_id=session.workspace_id,
            actor_user_id=actor.id,
            action="exam.session.submitted",
            resource_type="exam_session",
            resource_id=str(session.id),
            metadata={"percentage": percentage, "passed": passed, "readiness_score": readiness},
        )

        await self.db.commit()
        await self.db.refresh(result)
        return self._to_result_response(result)

    async def get_result(self, *, session_id: uuid.UUID) -> ExamResultResponse:
        res = (
            await self.db.execute(
                select(ExamResult).where(ExamResult.exam_session_id == session_id)
            )
        ).scalar_one_or_none()
        if res is None:
            raise NotFoundError("Exam result not found.", code="EXAM_RESULT_NOT_FOUND")
        return self._to_result_response(res)

    async def list_sessions(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> list[ExamSessionSummaryResponse]:
        rows = (
            await self.db.execute(
                select(ExamSession, ExamBlueprint.title, ExamResult)
                .join(ExamBlueprint, ExamBlueprint.id == ExamSession.blueprint_id)
                .outerjoin(ExamResult, ExamResult.exam_session_id == ExamSession.id)
                .where(
                    ExamSession.workspace_id == workspace_id,
                    ExamSession.user_id == user_id,
                )
                .order_by(ExamSession.started_at.desc())
                .limit(25)
            )
        ).all()

        return [
            ExamSessionSummaryResponse(
                id=sess.id,
                blueprint_id=sess.blueprint_id,
                blueprint_title=str(bp_title),
                status=sess.status,
                started_at=sess.started_at,
                expires_at=sess.expires_at,
                submitted_at=sess.submitted_at,
                time_spent_seconds=sess.time_spent_seconds,
                percentage=res.percentage if res else None,
                passed=res.passed if res else None,
                readiness_score=res.readiness_score if res else None,
            )
            for sess, bp_title, res in rows
        ]

    @staticmethod
    def _to_bp_response(bp: ExamBlueprint) -> ExamBlueprintResponse:
        return ExamBlueprintResponse(
            id=bp.id,
            workspace_id=bp.workspace_id,
            title=bp.title,
            description=bp.description,
            duration_minutes=bp.duration_minutes,
            passing_score=bp.passing_score,
            question_count=bp.question_count,
            topic_weights=dict(bp.topic_weights or {}),
            difficulty_distribution=dict(bp.difficulty_distribution or {}),
            created_at=bp.created_at,
        )

    @staticmethod
    def _to_result_response(res: ExamResult) -> ExamResultResponse:
        return ExamResultResponse(
            id=res.id,
            exam_session_id=res.exam_session_id,
            workspace_id=res.workspace_id,
            score_earned=res.score_earned,
            score_possible=res.score_possible,
            percentage=res.percentage,
            passed=res.passed,
            readiness_score=res.readiness_score,
            topic_breakdown=[
                ExamTopicBreakdownItem(**item) for item in (res.topic_breakdown or [])
            ],
            weak_concepts=list(res.weak_concepts or []),
            recommendations=list(res.recommendations or []),
            created_at=res.created_at,
        )

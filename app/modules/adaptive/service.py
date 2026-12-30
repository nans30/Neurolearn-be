import math
import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.modules.adaptive.mastery import get_workspace_mastery_summary
from app.modules.adaptive.models import ConceptMastery, LearningGap, LearningRecommendation
from app.modules.adaptive.schemas import (
    AdaptiveDashboardResponse,
    LearningGapResponse,
    LearningPathStepResponse,
    LearningRecommendationResponse,
)
from app.modules.flashcards.models import Flashcard
from app.modules.knowledge.models import Concept, ConceptRelation


def estimate_retention(
    *,
    mastery_score: float,
    evidence_count: int,
    last_evidence_at: datetime | None,
    now: datetime | None = None,
) -> float:
    """Deterministic exponential forgetting curve anchored on mastery & evidence stability."""
    if mastery_score <= 0.0 or last_evidence_at is None:
        return 0.0
    ref_now = now or datetime.now(UTC)
    days_elapsed = max(0.0, (ref_now - last_evidence_at).total_seconds() / 86400.0)
    # Effective stability grows with repeated successful evidence (4..28 days)
    stability_days = 4.0 + min(24.0, evidence_count * 3.0)
    retained = mastery_score * math.exp(-days_elapsed / stability_days)
    return round(max(0.0, min(100.0, retained)), 1)


class AdaptiveService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def analyze_workspace(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> AdaptiveDashboardResponse:
        """Deterministically detect learning gaps, estimate retention, and build recommendations."""
        now = datetime.now(UTC)
        concepts = list(
            (
                await self.db.execute(
                    select(Concept)
                    .where(Concept.workspace_id == workspace_id)
                    .order_by(Concept.importance_score.desc(), Concept.mention_count.desc())
                )
            )
            .scalars()
            .all()
        )

        mastery_rows = list(
            (
                await self.db.execute(
                    select(ConceptMastery).where(
                        ConceptMastery.workspace_id == workspace_id,
                        ConceptMastery.user_id == user_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        mastery_by_concept = {m.concept_id: m for m in mastery_rows}

        relations = list(
            (
                await self.db.execute(
                    select(ConceptRelation).where(ConceptRelation.workspace_id == workspace_id)
                )
            )
            .scalars()
            .all()
        )
        prereqs_by_target: dict[uuid.UUID, list[uuid.UUID]] = {}
        for rel in relations:
            if rel.relation_type in {"prerequisite_of", "part_of"}:
                prereqs_by_target.setdefault(rel.target_concept_id, []).append(
                    rel.source_concept_id
                )

        existing_gaps = list(
            (
                await self.db.execute(
                    select(LearningGap).where(
                        LearningGap.workspace_id == workspace_id,
                        LearningGap.user_id == user_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        gap_by_concept = {g.concept_id: g for g in existing_gaps}

        # Refresh learning gaps deterministically
        open_gap_pairs: list[tuple[LearningGap, Concept]] = []
        for concept in concepts:
            cm = mastery_by_concept.get(concept.id)
            mastery_val = cm.mastery_score if cm else 0.0
            ev_count = cm.evidence_count if cm else 0
            retention_val = (
                estimate_retention(
                    mastery_score=mastery_val,
                    evidence_count=ev_count,
                    last_evidence_at=cm.last_evidence_at,
                    now=now,
                )
                if cm
                else 0.0
            )

            severity: str | None = None
            reason = ""
            if cm is None and concept.importance_score >= 0.45:
                severity = "medium"
                reason = (
                    f"Core workspace concept (importance {round(concept.importance_score * 100)}%) "
                    "has not been practiced yet."
                )
            elif cm is not None and (mastery_val < 50.0 or retention_val < 45.0):
                severity = "high"
                reason = (
                    f"Mastery ({round(mastery_val)}%) or estimated retention "
                    f"({round(retention_val)}%) is critically low based on {ev_count} attempt(s)."
                )
            elif cm is not None and (mastery_val < 75.0 or retention_val < 65.0):
                severity = "medium"
                reason = (
                    f"Mastery ({round(mastery_val)}%) needs targeted reinforcement "
                    f"(retention estimate {round(retention_val)}%)."
                )
            elif cm is not None and mastery_val < 85.0 and ev_count < 3:
                severity = "low"
                reason = (
                    f"Promising mastery ({round(mastery_val)}%), but only {ev_count} evidence "
                    "point(s) recorded—consolidate with one more spaced review."
                )

            existing = gap_by_concept.get(concept.id)
            if severity is not None:
                if existing is None:
                    gap = LearningGap(
                        workspace_id=workspace_id,
                        user_id=user_id,
                        concept_id=concept.id,
                        severity=severity,
                        current_mastery=mastery_val,
                        retention_estimate=retention_val,
                        reason=reason,
                        status="open",
                        detected_at=now,
                    )
                    self.db.add(gap)
                    gap_by_concept[concept.id] = gap
                    open_gap_pairs.append((gap, concept))
                else:
                    existing.severity = severity
                    existing.current_mastery = mastery_val
                    existing.retention_estimate = retention_val
                    existing.reason = reason
                    existing.status = "open"
                    existing.resolved_at = None
                    open_gap_pairs.append((existing, concept))
            elif existing is not None and existing.status == "open":
                existing.status = "resolved"
                existing.current_mastery = mastery_val
                existing.retention_estimate = retention_val
                existing.resolved_at = now

        await self.db.flush()

        # Refresh pending recommendations deterministically
        await self.db.execute(
            delete(LearningRecommendation).where(
                LearningRecommendation.workspace_id == workspace_id,
                LearningRecommendation.user_id == user_id,
                LearningRecommendation.status == "pending",
            )
        )

        due_cards_count = int(
            (
                await self.db.execute(
                    select(func.count(Flashcard.id)).where(
                        Flashcard.workspace_id == workspace_id,
                        Flashcard.deleted_at.is_(None),
                        Flashcard.due_at <= now,
                    )
                )
            ).scalar()
            or 0
        )

        if due_cards_count > 0:
            self.db.add(
                LearningRecommendation(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    concept_id=None,
                    action_type="review_flashcards",
                    priority_score=0.95,
                    title=f"Complete {due_cards_count} due FSRS flashcard(s)",
                    rationale=(
                        "Timely spaced-repetition reviews prevent memory decay at peak efficiency."
                    ),
                    estimated_minutes=min(30, max(5, due_cards_count * 2)),
                    status="pending",
                )
            )

        severity_rank = {"high": 3, "medium": 2, "low": 1}
        open_gap_pairs.sort(
            key=lambda pair: (
                -severity_rank.get(pair[0].severity, 0),
                pair[0].current_mastery,
                -pair[1].importance_score,
            )
        )

        for gap, concept in open_gap_pairs[:5]:
            if gap.severity == "high":
                action_type = "study_tutor"
                title = f"Rebuild understanding of '{concept.name}' with AI Tutor"
                est_min = 20
            elif gap.current_mastery == 0.0:
                action_type = "take_quiz"
                title = f"Assess baseline mastery for '{concept.name}'"
                est_min = 15
            else:
                action_type = "review_flashcards"
                title = f"Reinforce '{concept.name}' via active recall & quiz"
                est_min = 15

            priority = round(
                min(
                    1.0,
                    0.5 * ((100.0 - gap.retention_estimate) / 100.0)
                    + 0.3 * concept.importance_score
                    + (0.2 if gap.severity == "high" else 0.1),
                ),
                3,
            )
            self.db.add(
                LearningRecommendation(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    concept_id=concept.id,
                    action_type=action_type,
                    priority_score=priority,
                    title=title,
                    rationale=gap.reason,
                    estimated_minutes=est_min,
                    status="pending",
                )
            )

        await self.db.commit()
        return await self.get_dashboard(workspace_id=workspace_id, user_id=user_id)

    async def get_dashboard(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> AdaptiveDashboardResponse:
        now = datetime.now(UTC)
        summary = await get_workspace_mastery_summary(
            self.db,
            workspace_id=workspace_id,
            user_id=user_id,
        )

        concepts = list(
            (await self.db.execute(select(Concept).where(Concept.workspace_id == workspace_id)))
            .scalars()
            .all()
        )
        concept_by_id = {c.id: c for c in concepts}

        mastery_rows = list(
            (
                await self.db.execute(
                    select(ConceptMastery).where(
                        ConceptMastery.workspace_id == workspace_id,
                        ConceptMastery.user_id == user_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        mastery_by_concept = {m.concept_id: m for m in mastery_rows}

        retentions = [
            estimate_retention(
                mastery_score=m.mastery_score,
                evidence_count=m.evidence_count,
                last_evidence_at=m.last_evidence_at,
                now=now,
            )
            for m in mastery_rows
        ]
        avg_retention = round(sum(retentions) / len(retentions), 1) if retentions else 0.0

        gap_rows = (
            await self.db.execute(
                select(LearningGap, Concept.name)
                .join(Concept, Concept.id == LearningGap.concept_id)
                .where(
                    LearningGap.workspace_id == workspace_id,
                    LearningGap.user_id == user_id,
                    LearningGap.status == "open",
                )
                .order_by(LearningGap.current_mastery.asc())
            )
        ).all()
        gaps = [
            LearningGapResponse(
                id=g.id,
                concept_id=g.concept_id,
                concept_name=str(name),
                severity=g.severity,
                current_mastery=g.current_mastery,
                retention_estimate=g.retention_estimate,
                reason=g.reason,
                status=g.status,
                detected_at=g.detected_at,
            )
            for g, name in gap_rows
        ]

        rec_rows = (
            await self.db.execute(
                select(LearningRecommendation, Concept.name)
                .outerjoin(Concept, Concept.id == LearningRecommendation.concept_id)
                .where(
                    LearningRecommendation.workspace_id == workspace_id,
                    LearningRecommendation.user_id == user_id,
                    LearningRecommendation.status == "pending",
                )
                .order_by(LearningRecommendation.priority_score.desc())
                .limit(10)
            )
        ).all()
        recommendations = [
            LearningRecommendationResponse(
                id=r.id,
                concept_id=r.concept_id,
                concept_name=str(name) if name else None,
                action_type=r.action_type,
                priority_score=r.priority_score,
                title=r.title,
                rationale=r.rationale,
                estimated_minutes=r.estimated_minutes,
                status=r.status,
                created_at=r.created_at,
            )
            for r, name in rec_rows
        ]

        # Build prerequisite-ordered dynamic learning path
        relations = list(
            (
                await self.db.execute(
                    select(ConceptRelation).where(ConceptRelation.workspace_id == workspace_id)
                )
            )
            .scalars()
            .all()
        )
        prereq_map: dict[uuid.UUID, list[str]] = {}
        prereq_degree: dict[uuid.UUID, int] = {}
        for rel in relations:
            src = concept_by_id.get(rel.source_concept_id)
            if src and rel.relation_type in {"prerequisite_of", "part_of"}:
                prereq_map.setdefault(rel.target_concept_id, []).append(src.name)
                prereq_degree[rel.target_concept_id] = (
                    prereq_degree.get(rel.target_concept_id, 0) + 1
                )

        path_candidates: list[tuple[int, float, float, Concept, float, float]] = []
        for c in concepts:
            cm = mastery_by_concept.get(c.id)
            m_score = cm.mastery_score if cm else 0.0
            r_score = (
                estimate_retention(
                    mastery_score=m_score,
                    evidence_count=cm.evidence_count,
                    last_evidence_at=cm.last_evidence_at,
                    now=now,
                )
                if cm
                else 0.0
            )
            if m_score < 85.0:
                path_candidates.append(
                    (
                        prereq_degree.get(c.id, 0),
                        m_score,
                        -c.importance_score,
                        c,
                        m_score,
                        r_score,
                    )
                )

        path_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
        learning_path: list[LearningPathStepResponse] = []
        for step_num, (_, _, _, c, m_score, r_score) in enumerate(path_candidates[:8], start=1):
            action = (
                "study_tutor"
                if m_score < 50.0
                else "review_flashcards"
                if m_score < 75.0
                else "take_quiz"
            )
            reason = (
                "Foundational concept needing mastery before advanced topics."
                if prereq_degree.get(c.id, 0) == 0 and m_score < 70.0
                else f"Current mastery {round(m_score)}% · retention {round(r_score)}%."
            )
            learning_path.append(
                LearningPathStepResponse(
                    step_number=step_num,
                    concept_id=c.id,
                    concept_name=c.name,
                    current_mastery=m_score,
                    retention_estimate=r_score,
                    importance_score=c.importance_score,
                    recommended_action=action,
                    reason=reason,
                    prerequisite_names=prereq_map.get(c.id, []),
                )
            )

        return AdaptiveDashboardResponse(
            average_mastery=float(summary["average_mastery"]),  # type: ignore[arg-type]
            average_retention=avg_retention,
            tracked_concepts=int(summary["tracked_concepts"]),  # type: ignore[arg-type]
            total_workspace_concepts=len(concepts),
            open_gaps_count=len(gaps),
            gaps=gaps,
            recommendations=recommendations,
            learning_path=learning_path,
            recent_history=summary["recent_history"],  # type: ignore[arg-type]
        )

    async def update_recommendation_status(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        recommendation_id: uuid.UUID,
        new_status: str,
    ) -> LearningRecommendationResponse:
        rec = (
            await self.db.execute(
                select(LearningRecommendation).where(
                    LearningRecommendation.id == recommendation_id,
                    LearningRecommendation.workspace_id == workspace_id,
                    LearningRecommendation.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if rec is None:
            raise AppError(
                code="RECOMMENDATION_NOT_FOUND",
                message="Learning recommendation not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        rec.status = new_status
        await self.db.commit()
        await self.db.refresh(rec)
        return LearningRecommendationResponse(
            id=rec.id,
            concept_id=rec.concept_id,
            concept_name=None,
            action_type=rec.action_type,
            priority_score=rec.priority_score,
            title=rec.title,
            rationale=rec.rationale,
            estimated_minutes=rec.estimated_minutes,
            status=rec.status,
            created_at=rec.created_at,
        )

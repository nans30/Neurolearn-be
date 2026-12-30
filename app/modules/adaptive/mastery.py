"""Deterministic Evidence-Based Concept Mastery Estimator.

Calculates explainable mastery percentages (0..100) from real quiz and flashcard
evidence, preserving every transition in `concept_mastery_history`.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.adaptive.models import ConceptMastery, ConceptMasteryHistory
from app.modules.knowledge.models import Concept


def compute_next_mastery(
    *,
    current_mastery: float,
    evidence_count: int,
    evidence_score_0_to_1: float,
    evidence_weight: float,
) -> tuple[float, float]:
    """Return (new_mastery_0_to_100, new_confidence_0_to_1).

    Uses bounded exponential recency blending anchored toward real accuracy:
    - First observation initializes cleanly from a conservative prior (35%) blended with evidence.
    - Subsequent observations blend with adaptive step alpha scaled by evidence_weight
      (quizzes carry higher weight than self-rated flashcards).
    """
    target = max(0.0, min(100.0, evidence_score_0_to_1 * 100.0))
    if evidence_count == 0:
        # Conservative Bayesian-style initial estimate so 1 lucky answer != 100% mastery
        new_mastery = round(0.35 * 50.0 + 0.65 * target, 2)
    else:
        alpha = min(0.45, max(0.15, evidence_weight / (1.0 + 0.15 * min(evidence_count, 10))))
        new_mastery = round((1.0 - alpha) * current_mastery + alpha * target, 2)

    new_mastery = max(0.0, min(100.0, new_mastery))
    new_confidence = round(min(1.0, (evidence_count + 1) / 6.0), 2)
    return new_mastery, new_confidence


async def record_concept_evidence(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    concept_id: uuid.UUID,
    evidence_source: str,
    evidence_score: float,
    is_success: bool,
    evidence_ref_id: uuid.UUID | None = None,
) -> ConceptMastery:
    """Update ConceptMastery and append an immutable ConceptMasteryHistory entry."""
    record = (
        await db.execute(
            select(ConceptMastery).where(
                ConceptMastery.workspace_id == workspace_id,
                ConceptMastery.user_id == user_id,
                ConceptMastery.concept_id == concept_id,
            )
        )
    ).scalar_one_or_none()

    weight = 0.55 if evidence_source == "quiz_attempt" else 0.35
    now = datetime.now(UTC)

    if record is None:
        mastery_before = 0.0
        new_mastery, new_confidence = compute_next_mastery(
            current_mastery=0.0,
            evidence_count=0,
            evidence_score_0_to_1=evidence_score,
            evidence_weight=weight,
        )
        record = ConceptMastery(
            workspace_id=workspace_id,
            user_id=user_id,
            concept_id=concept_id,
            mastery_score=new_mastery,
            confidence_score=new_confidence,
            evidence_count=1,
            quiz_correct_count=1 if (evidence_source == "quiz_attempt" and is_success) else 0,
            quiz_total_count=1 if evidence_source == "quiz_attempt" else 0,
            flashcard_success_count=(
                1 if (evidence_source == "flashcard_review" and is_success) else 0
            ),
            flashcard_total_count=1 if evidence_source == "flashcard_review" else 0,
            last_evidence_at=now,
            last_evidence_type=evidence_source,
        )
        db.add(record)
    else:
        mastery_before = record.mastery_score
        new_mastery, new_confidence = compute_next_mastery(
            current_mastery=record.mastery_score,
            evidence_count=record.evidence_count,
            evidence_score_0_to_1=evidence_score,
            evidence_weight=weight,
        )
        record.mastery_score = new_mastery
        record.confidence_score = new_confidence
        record.evidence_count += 1
        if evidence_source == "quiz_attempt":
            record.quiz_total_count += 1
            if is_success:
                record.quiz_correct_count += 1
        elif evidence_source == "flashcard_review":
            record.flashcard_total_count += 1
            if is_success:
                record.flashcard_success_count += 1
        record.last_evidence_at = now
        record.last_evidence_type = evidence_source

    history = ConceptMasteryHistory(
        workspace_id=workspace_id,
        user_id=user_id,
        concept_id=concept_id,
        mastery_before=mastery_before,
        mastery_after=record.mastery_score,
        delta=round(record.mastery_score - mastery_before, 2),
        evidence_source=evidence_source,
        evidence_ref_id=evidence_ref_id,
        is_success=is_success,
        recorded_at=now,
    )
    db.add(history)
    await db.flush()
    return record


async def get_workspace_mastery_summary(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> dict[str, object]:
    """Return user's concept mastery estimates, priority weak concepts, and recent history."""
    rows = (
        await db.execute(
            select(ConceptMastery, Concept.name)
            .join(Concept, Concept.id == ConceptMastery.concept_id)
            .where(
                ConceptMastery.workspace_id == workspace_id,
                ConceptMastery.user_id == user_id,
            )
            .order_by(ConceptMastery.mastery_score.asc())
        )
    ).all()

    items = [
        {
            "concept_id": str(cm.concept_id),
            "concept_name": str(concept_name),
            "mastery_score": cm.mastery_score,
            "confidence_score": cm.confidence_score,
            "evidence_count": cm.evidence_count,
            "quiz_correct_count": cm.quiz_correct_count,
            "quiz_total_count": cm.quiz_total_count,
            "flashcard_success_count": cm.flashcard_success_count,
            "flashcard_total_count": cm.flashcard_total_count,
            "last_evidence_at": cm.last_evidence_at,
        }
        for cm, concept_name in rows
    ]

    avg_mastery = (
        round(sum(item["mastery_score"] for item in items) / len(items), 1) if items else 0.0
    )
    priority_weak = [item for item in items if item["mastery_score"] < 70.0][:5]

    hist_rows = (
        await db.execute(
            select(ConceptMasteryHistory, Concept.name)
            .join(Concept, Concept.id == ConceptMasteryHistory.concept_id)
            .where(
                ConceptMasteryHistory.workspace_id == workspace_id,
                ConceptMasteryHistory.user_id == user_id,
            )
            .order_by(ConceptMasteryHistory.recorded_at.desc())
            .limit(20)
        )
    ).all()

    history = [
        {
            "id": str(h.id),
            "concept_id": str(h.concept_id),
            "concept_name": str(name),
            "mastery_before": h.mastery_before,
            "mastery_after": h.mastery_after,
            "delta": h.delta,
            "evidence_source": h.evidence_source,
            "is_success": h.is_success,
            "recorded_at": h.recorded_at,
        }
        for h, name in hist_rows
    ]

    return {
        "average_mastery": avg_mastery,
        "tracked_concepts": len(items),
        "concepts": items,
        "priority_review": priority_weak,
        "recent_history": history,
    }

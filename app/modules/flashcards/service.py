import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.modules.adaptive.mastery import record_concept_evidence
from app.modules.flashcards.fsrs import FSRSCardState, schedule_fsrs_review
from app.modules.flashcards.models import Flashcard, FlashcardDeck, FlashcardReview
from app.modules.flashcards.schemas import (
    CardCreateRequest,
    CardReviewRequest,
    CardReviewResponse,
    DeckCreateRequest,
    DeckDetailResponse,
    DeckSummaryResponse,
    FlashcardResponse,
)
from app.modules.knowledge.models import Concept
from app.modules.users.models import User

RATING_TO_EVIDENCE_SCORE: dict[int, float] = {
    1: 0.0,  # Again
    2: 0.55,  # Hard
    3: 0.85,  # Good
    4: 1.0,  # Easy
}


class FlashcardService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create_deck(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: DeckCreateRequest,
    ) -> DeckDetailResponse:
        deck = FlashcardDeck(
            workspace_id=workspace_id,
            created_by=actor.id,
            title=payload.title.strip(),
            description=payload.description.strip() if payload.description else None,
            source_document_ids=[],
        )
        self.db.add(deck)
        await self.db.flush()

        cards: list[Flashcard] = []
        if payload.auto_generate:
            concepts = list(
                (
                    await self.db.execute(
                        select(Concept)
                        .where(Concept.workspace_id == workspace_id)
                        .order_by(Concept.importance_score.desc(), Concept.mention_count.desc())
                        .limit(payload.card_count)
                    )
                )
                .scalars()
                .all()
            )
            doc_ids: set[str] = set()
            for concept in concepts:
                if concept.document_id:
                    doc_ids.add(str(concept.document_id))
                card = Flashcard(
                    deck_id=deck.id,
                    workspace_id=workspace_id,
                    concept_id=concept.id,
                    front=f"Explain the concept: {concept.name}",
                    back=concept.definition
                    or (
                        f"Core workspace concept '{concept.name}' "
                        f"({concept.mention_count} mentions)."
                    ),
                    hint=f"Workspace concept · importance {round(concept.importance_score * 100)}%",
                    source_citation={
                        "concept_id": str(concept.id),
                        "concept_name": concept.name,
                        "document_id": str(concept.document_id) if concept.document_id else None,
                    },
                    due_at=datetime.now(UTC),
                )
                self.db.add(card)
                cards.append(card)
            deck.source_document_ids = sorted(doc_ids)

        await self.db.commit()
        await self.db.refresh(deck)
        for c in cards:
            await self.db.refresh(c)

        return DeckDetailResponse(
            id=deck.id,
            workspace_id=deck.workspace_id,
            title=deck.title,
            description=deck.description,
            total_cards=len(cards),
            due_cards=len(cards),
            created_at=deck.created_at,
            updated_at=deck.updated_at,
            cards=[FlashcardResponse.model_validate(c) for c in cards],
        )

    async def list_decks(self, workspace_id: uuid.UUID) -> list[DeckSummaryResponse]:
        decks = list(
            (
                await self.db.execute(
                    select(FlashcardDeck)
                    .where(
                        FlashcardDeck.workspace_id == workspace_id,
                        FlashcardDeck.deleted_at.is_(None),
                    )
                    .order_by(FlashcardDeck.updated_at.desc())
                )
            )
            .scalars()
            .all()
        )
        now = datetime.now(UTC)
        results: list[DeckSummaryResponse] = []
        for deck in decks:
            total = int(
                (
                    await self.db.execute(
                        select(func.count(Flashcard.id)).where(
                            Flashcard.deck_id == deck.id,
                            Flashcard.deleted_at.is_(None),
                        )
                    )
                ).scalar()
                or 0
            )
            due = int(
                (
                    await self.db.execute(
                        select(func.count(Flashcard.id)).where(
                            Flashcard.deck_id == deck.id,
                            Flashcard.deleted_at.is_(None),
                            Flashcard.due_at <= now,
                        )
                    )
                ).scalar()
                or 0
            )
            results.append(
                DeckSummaryResponse(
                    id=deck.id,
                    workspace_id=deck.workspace_id,
                    title=deck.title,
                    description=deck.description,
                    total_cards=total,
                    due_cards=due,
                    created_at=deck.created_at,
                    updated_at=deck.updated_at,
                )
            )
        return results

    async def _get_deck(self, workspace_id: uuid.UUID, deck_id: uuid.UUID) -> FlashcardDeck:
        deck = (
            await self.db.execute(
                select(FlashcardDeck).where(
                    FlashcardDeck.id == deck_id,
                    FlashcardDeck.workspace_id == workspace_id,
                    FlashcardDeck.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if deck is None:
            raise AppError(
                code="DECK_NOT_FOUND",
                message="Flashcard deck not found in this workspace.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        return deck

    async def get_deck_detail(
        self,
        *,
        workspace_id: uuid.UUID,
        deck_id: uuid.UUID,
    ) -> DeckDetailResponse:
        deck = await self._get_deck(workspace_id, deck_id)
        cards = list(
            (
                await self.db.execute(
                    select(Flashcard)
                    .where(Flashcard.deck_id == deck.id, Flashcard.deleted_at.is_(None))
                    .order_by(Flashcard.due_at.asc(), Flashcard.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        now = datetime.now(UTC)
        due_count = sum(1 for c in cards if c.due_at <= now)
        return DeckDetailResponse(
            id=deck.id,
            workspace_id=deck.workspace_id,
            title=deck.title,
            description=deck.description,
            total_cards=len(cards),
            due_cards=due_count,
            created_at=deck.created_at,
            updated_at=deck.updated_at,
            cards=[FlashcardResponse.model_validate(c) for c in cards],
        )

    async def delete_deck(self, *, workspace_id: uuid.UUID, deck_id: uuid.UUID) -> None:
        deck = await self._get_deck(workspace_id, deck_id)
        deck.deleted_at = datetime.now(UTC)
        await self.db.commit()

    async def add_card(
        self,
        *,
        workspace_id: uuid.UUID,
        deck_id: uuid.UUID,
        payload: CardCreateRequest,
    ) -> FlashcardResponse:
        deck = await self._get_deck(workspace_id, deck_id)
        card = Flashcard(
            deck_id=deck.id,
            workspace_id=workspace_id,
            concept_id=payload.concept_id,
            front=payload.front.strip(),
            back=payload.back.strip(),
            hint=payload.hint.strip() if payload.hint else None,
            source_citation={},
            due_at=datetime.now(UTC),
        )
        self.db.add(card)
        await self.db.commit()
        await self.db.refresh(card)
        return FlashcardResponse.model_validate(card)

    async def list_due_cards(
        self,
        *,
        workspace_id: uuid.UUID,
        deck_id: uuid.UUID,
    ) -> list[FlashcardResponse]:
        await self._get_deck(workspace_id, deck_id)
        now = datetime.now(UTC)
        cards = list(
            (
                await self.db.execute(
                    select(Flashcard)
                    .where(
                        Flashcard.deck_id == deck_id,
                        Flashcard.workspace_id == workspace_id,
                        Flashcard.deleted_at.is_(None),
                        Flashcard.due_at <= now,
                    )
                    .order_by(Flashcard.due_at.asc())
                    .limit(30)
                )
            )
            .scalars()
            .all()
        )
        return [FlashcardResponse.model_validate(c) for c in cards]

    async def review_card(
        self,
        *,
        workspace_id: uuid.UUID,
        card_id: uuid.UUID,
        user: User,
        payload: CardReviewRequest,
    ) -> CardReviewResponse:
        card = (
            await self.db.execute(
                select(Flashcard).where(
                    Flashcard.id == card_id,
                    Flashcard.workspace_id == workspace_id,
                    Flashcard.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if card is None:
            raise AppError(
                code="FLASHCARD_NOT_FOUND",
                message="Flashcard not found in this workspace.",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        now = datetime.now(UTC)
        prev_state = card.state
        prev_stability = card.stability
        prev_difficulty = card.difficulty

        fsrs_next = schedule_fsrs_review(
            FSRSCardState(
                stability=card.stability,
                difficulty=card.difficulty,
                elapsed_days=card.elapsed_days,
                scheduled_days=card.scheduled_days,
                reps=card.reps,
                lapses=card.lapses,
                state=card.state,
                last_reviewed_at=card.last_reviewed_at,
            ),
            rating=payload.rating,
            now=now,
        )

        card.stability = fsrs_next.stability
        card.difficulty = fsrs_next.difficulty
        card.elapsed_days = fsrs_next.elapsed_days
        card.scheduled_days = fsrs_next.scheduled_days
        card.reps = fsrs_next.reps
        card.lapses = fsrs_next.lapses
        card.state = fsrs_next.state
        card.due_at = fsrs_next.due_at
        card.last_reviewed_at = now

        review = FlashcardReview(
            flashcard_id=card.id,
            workspace_id=workspace_id,
            user_id=user.id,
            rating=payload.rating,
            state_before=prev_state,
            state_after=fsrs_next.state,
            stability_before=prev_stability,
            stability_after=fsrs_next.stability,
            difficulty_before=prev_difficulty,
            difficulty_after=fsrs_next.difficulty,
            scheduled_days=fsrs_next.scheduled_days,
            reviewed_at=now,
        )
        self.db.add(review)
        await self.db.flush()

        mastery_updated = False
        if card.concept_id is not None:
            await record_concept_evidence(
                self.db,
                workspace_id=workspace_id,
                user_id=user.id,
                concept_id=card.concept_id,
                evidence_source="flashcard_review",
                evidence_score=RATING_TO_EVIDENCE_SCORE[payload.rating],
                is_success=payload.rating >= 3,
                evidence_ref_id=review.id,
            )
            mastery_updated = True

        await self.db.commit()
        await self.db.refresh(card)

        return CardReviewResponse(
            card=FlashcardResponse.model_validate(card),
            review_id=review.id,
            rating=payload.rating,
            scheduled_days=fsrs_next.scheduled_days,
            retrievability=fsrs_next.retrievability,
            mastery_updated=mastery_updated,
        )

    async def delete_card(self, *, workspace_id: uuid.UUID, card_id: uuid.UUID) -> None:
        card = (
            await self.db.execute(
                select(Flashcard).where(
                    Flashcard.id == card_id,
                    Flashcard.workspace_id == workspace_id,
                    Flashcard.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if card is None:
            raise AppError(
                code="FLASHCARD_NOT_FOUND",
                message="Flashcard not found in this workspace.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        card.deleted_at = datetime.now(UTC)
        await self.db.commit()

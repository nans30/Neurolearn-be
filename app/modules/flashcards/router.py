import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.flashcards.schemas import (
    CardCreateRequest,
    CardReviewRequest,
    CardReviewResponse,
    DeckCreateRequest,
    DeckDetailResponse,
    DeckSummaryResponse,
    FlashcardResponse,
)
from app.modules.flashcards.service import FlashcardService
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access

router = APIRouter(
    prefix="/workspaces/{workspace_id}/flashcards",
    tags=["Flashcards & FSRS"],
)


@router.post(
    "/decks",
    response_model=DeckDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a flashcard deck (manual or auto-generated from workspace concepts)",
)
async def create_deck(
    payload: DeckCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> DeckDetailResponse:
    return await FlashcardService(db).create_deck(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        payload=payload,
    )


@router.get(
    "/decks",
    response_model=list[DeckSummaryResponse],
    summary="List flashcard decks with due counts",
)
async def list_decks(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[DeckSummaryResponse]:
    return await FlashcardService(db).list_decks(ctx.workspace.id)


@router.get(
    "/decks/{deck_id}",
    response_model=DeckDetailResponse,
    summary="Get flashcard deck details and cards",
)
async def get_deck(
    deck_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> DeckDetailResponse:
    return await FlashcardService(db).get_deck_detail(
        workspace_id=ctx.workspace.id,
        deck_id=deck_id,
    )


@router.delete(
    "/decks/{deck_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a flashcard deck",
)
async def delete_deck(
    deck_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await FlashcardService(db).delete_deck(workspace_id=ctx.workspace.id, deck_id=deck_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/decks/{deck_id}/cards",
    response_model=FlashcardResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a manual flashcard to a deck",
)
async def add_card(
    deck_id: uuid.UUID,
    payload: CardCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> FlashcardResponse:
    return await FlashcardService(db).add_card(
        workspace_id=ctx.workspace.id,
        deck_id=deck_id,
        payload=payload,
    )


@router.get(
    "/decks/{deck_id}/due",
    response_model=list[FlashcardResponse],
    summary="Get cards currently due for FSRS spaced repetition review",
)
async def list_due_cards(
    deck_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[FlashcardResponse]:
    return await FlashcardService(db).list_due_cards(
        workspace_id=ctx.workspace.id,
        deck_id=deck_id,
    )


@router.post(
    "/cards/{card_id}/review",
    response_model=CardReviewResponse,
    summary="Record an FSRS review rating (1=Again, 2=Hard, 3=Good, 4=Easy) and update mastery",
)
async def review_card(
    card_id: uuid.UUID,
    payload: CardReviewRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> CardReviewResponse:
    return await FlashcardService(db).review_card(
        workspace_id=ctx.workspace.id,
        card_id=card_id,
        user=ctx.user,
        payload=payload,
    )


@router.delete(
    "/cards/{card_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a flashcard",
)
async def delete_card(
    card_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await FlashcardService(db).delete_card(workspace_id=ctx.workspace.id, card_id=card_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

import uuid

from fastapi import APIRouter, Depends, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.tutor.schemas import (
    ConversationCreateRequest,
    ConversationDetailResponse,
    ConversationResponse,
    MessageSendRequest,
    TutorTurnResponse,
)
from app.modules.tutor.service import TutorService
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access

router = APIRouter(prefix="/workspaces/{workspace_id}/tutor", tags=["AI Personal Tutor"])


@router.post(
    "/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new AI Tutor conversation inside a workspace",
)
async def create_conversation(
    payload: ConversationCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> ConversationResponse:
    return await TutorService(db).create_conversation(
        workspace_id=ctx.workspace.id,
        user=ctx.user,
        payload=payload,
    )


@router.get(
    "/conversations",
    response_model=list[ConversationResponse],
    summary="List user's AI Tutor conversations in a workspace",
)
async def list_conversations(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[ConversationResponse]:
    return await TutorService(db).list_conversations(
        workspace_id=ctx.workspace.id,
        user=ctx.user,
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
    summary="Get a conversation with full message and citation history",
)
async def get_conversation(
    conversation_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> ConversationDetailResponse:
    return await TutorService(db).get_conversation_detail(
        workspace_id=ctx.workspace.id,
        conversation_id=conversation_id,
        user=ctx.user,
    )


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation",
)
async def delete_conversation(
    conversation_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await TutorService(db).delete_conversation(
        workspace_id=ctx.workspace.id,
        conversation_id=conversation_id,
        user=ctx.user,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=TutorTurnResponse,
    summary="Send a question and receive a grounded AI Tutor response with citations",
)
async def send_message(
    conversation_id: uuid.UUID,
    payload: MessageSendRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> TutorTurnResponse:
    return await TutorService(db).send_message(
        workspace_id=ctx.workspace.id,
        conversation_id=conversation_id,
        user=ctx.user,
        payload=payload,
    )


@router.post(
    "/conversations/{conversation_id}/stream",
    summary="Stream a grounded AI Tutor response over Server-Sent Events (SSE)",
)
async def stream_message(
    conversation_id: uuid.UUID,
    payload: MessageSendRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    generator = TutorService(db).stream_message(
        workspace_id=ctx.workspace.id,
        conversation_id=conversation_id,
        user=ctx.user,
        payload=payload,
    )
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

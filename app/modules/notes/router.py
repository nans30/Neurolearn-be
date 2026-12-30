import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.notes.schemas import NoteCreateRequest, NoteResponse, NoteUpdateRequest
from app.modules.notes.service import NotesService
from app.modules.users.models import User
from app.modules.workspaces.dependencies import (
    WorkspaceContext,
    require_workspace_access,
    verify_workspace_membership,
)

router = APIRouter(prefix="/notes", tags=["Notes"])


@router.get(
    "/workspaces/{workspace_id}",
    response_model=list[NoteResponse],
    summary="List collaborative notes in a workspace",
)
async def list_workspace_notes(
    tag: str | None = Query(default=None, max_length=64),
    search: str | None = Query(default=None, max_length=120),
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[NoteResponse]:
    return await NotesService(db).list_notes(
        workspace_id=ctx.workspace.id,
        tag=tag,
        search=search,
    )


@router.post(
    "/workspaces/{workspace_id}",
    response_model=NoteResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a workspace note with tags",
)
async def create_workspace_note(
    payload: NoteCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> NoteResponse:
    return await NotesService(db).create_note(
        workspace_id=ctx.workspace.id,
        author_id=ctx.user.id,
        payload=payload,
    )


@router.patch(
    "/{note_id}",
    response_model=NoteResponse,
    summary="Update a workspace note",
)
async def update_note(
    note_id: uuid.UUID,
    payload: NoteUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NoteResponse:
    svc = NotesService(db)
    note = await svc.get_note_model(note_id=note_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=note.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor"),
    )
    return await svc.update_note(note=note, payload=payload)


@router.delete(
    "/{note_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft delete a workspace note",
)
async def delete_note(
    note_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    svc = NotesService(db)
    note = await svc.get_note_model(note_id=note_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=note.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor"),
    )
    await svc.delete_note(note=note)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

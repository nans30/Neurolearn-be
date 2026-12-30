import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.users.models import User
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access
from app.modules.workspaces.schemas import (
    WorkspaceActivityResponse,
    WorkspaceCategory,
    WorkspaceCreateRequest,
    WorkspaceMemberAddRequest,
    WorkspaceMemberResponse,
    WorkspaceMemberUpdateRequest,
    WorkspaceResponse,
    WorkspaceUpdateRequest,
)
from app.modules.workspaces.service import WorkspaceService
from app.shared.schemas import PaginatedResponse

router = APIRouter(prefix="/workspaces", tags=["Workspaces"])


@router.post(
    "",
    response_model=WorkspaceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new learning workspace",
)
async def create_workspace(
    payload: WorkspaceCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceResponse:
    return await WorkspaceService(db).create_workspace(current_user, payload)


@router.get(
    "",
    response_model=PaginatedResponse[WorkspaceResponse],
    summary="List workspaces accessible by the current user",
)
async def list_workspaces(
    category: WorkspaceCategory | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    include_archived: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[WorkspaceResponse]:
    return await WorkspaceService(db).list_workspaces(
        current_user,
        category=category,
        search=search,
        include_archived=include_archived,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    summary="Get workspace details",
)
async def get_workspace(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceResponse:
    return await WorkspaceService(db).get_workspace(ctx.workspace, ctx.membership)


@router.patch(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    summary="Update workspace metadata or settings",
)
async def update_workspace(
    payload: WorkspaceUpdateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceResponse:
    return await WorkspaceService(db).update_workspace(
        workspace=ctx.workspace,
        membership=ctx.membership,
        actor=ctx.user,
        payload=payload,
    )


@router.delete(
    "/{workspace_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft delete a workspace (owner only)",
)
async def delete_workspace(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await WorkspaceService(db).delete_workspace(workspace=ctx.workspace, actor=ctx.user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{workspace_id}/members",
    response_model=list[WorkspaceMemberResponse],
    summary="List workspace members",
)
async def list_workspace_members(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[WorkspaceMemberResponse]:
    return await WorkspaceService(db).list_members(ctx.workspace.id)


@router.post(
    "/{workspace_id}/members",
    response_model=WorkspaceMemberResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a member to the workspace (owner only)",
)
async def add_workspace_member(
    payload: WorkspaceMemberAddRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner")),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceMemberResponse:
    return await WorkspaceService(db).add_member(
        workspace=ctx.workspace,
        actor=ctx.user,
        payload=payload,
    )


@router.patch(
    "/{workspace_id}/members/{member_user_id}",
    response_model=WorkspaceMemberResponse,
    summary="Update a member's workspace role (owner only)",
)
async def update_workspace_member(
    member_user_id: uuid.UUID,
    payload: WorkspaceMemberUpdateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner")),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceMemberResponse:
    return await WorkspaceService(db).update_member_role(
        workspace=ctx.workspace,
        actor=ctx.user,
        member_user_id=member_user_id,
        payload=payload,
    )


@router.delete(
    "/{workspace_id}/members/{member_user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member from the workspace (owner only)",
)
async def remove_workspace_member(
    member_user_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await WorkspaceService(db).remove_member(
        workspace=ctx.workspace,
        actor=ctx.user,
        member_user_id=member_user_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{workspace_id}/activities",
    response_model=PaginatedResponse[WorkspaceActivityResponse],
    summary="List workspace activity history",
)
async def list_workspace_activities(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[WorkspaceActivityResponse]:
    return await WorkspaceService(db).list_activities(
        workspace_id=ctx.workspace.id,
        page=page,
        page_size=page_size,
    )

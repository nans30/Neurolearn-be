import uuid
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppError
from app.modules.auth.dependencies import get_current_user
from app.modules.users.models import User
from app.modules.workspaces.models import Workspace, WorkspaceMember
from app.modules.workspaces.repository import WorkspaceRepository
from app.modules.workspaces.schemas import WorkspaceRole
from app.modules.workspaces.service import assert_workspace_role


@dataclass(slots=True)
class WorkspaceContext:
    workspace: Workspace
    membership: WorkspaceMember
    user: User


def require_workspace_access(
    *allowed_roles: WorkspaceRole,
) -> Callable[..., WorkspaceContext]:
    """Verify the current user belongs to the workspace and holds an allowed role.

    Returns 404 when the workspace does not exist or the user is not a member,
    preventing resource existence leaks across private workspaces.
    """
    roles: tuple[WorkspaceRole, ...] = allowed_roles or ("owner", "editor", "viewer")

    async def _dependency(
        workspace_id: uuid.UUID,
        current_user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> WorkspaceContext:
        result = await WorkspaceRepository(db).get_workspace_and_membership(
            workspace_id=workspace_id,
            user_id=current_user.id,
        )
        if result is None:
            raise AppError(
                code="WORKSPACE_NOT_FOUND",
                message="Workspace not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        workspace, membership = result
        assert_workspace_role(membership, roles)
        return WorkspaceContext(workspace=workspace, membership=membership, user=current_user)

    return _dependency

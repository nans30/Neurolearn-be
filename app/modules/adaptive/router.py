from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.adaptive.mastery import get_workspace_mastery_summary
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access

router = APIRouter(
    prefix="/workspaces/{workspace_id}/adaptive",
    tags=["Adaptive Learning & Mastery"],
)


@router.get(
    "/mastery",
    summary="Get evidence-based concept mastery estimates, weak priorities, and mastery history",
)
async def get_mastery_overview(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    return await get_workspace_mastery_summary(
        db,
        workspace_id=ctx.workspace.id,
        user_id=ctx.user.id,
    )

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.analytics.schemas import AnalyticsOverviewResponse
from app.modules.analytics.service import AnalyticsService
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access

router = APIRouter(
    prefix="/workspaces/{workspace_id}/analytics",
    tags=["Learning Analytics"],
)


@router.get(
    "/overview",
    response_model=AnalyticsOverviewResponse,
    summary="Get real database-backed learning analytics, streaks, and daily study series",
)
async def get_analytics_overview(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> AnalyticsOverviewResponse:
    return await AnalyticsService(db).get_workspace_overview(
        workspace_id=ctx.workspace.id,
        user_id=ctx.user.id,
    )

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.adaptive.mastery import get_workspace_mastery_summary
from app.modules.adaptive.schemas import (
    AdaptiveDashboardResponse,
    LearningRecommendationResponse,
    RecommendationStatusUpdateRequest,
)
from app.modules.adaptive.service import AdaptiveService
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


@router.post(
    "/analyze",
    response_model=AdaptiveDashboardResponse,
    summary="Recalculate retention decay, detect learning gaps, and generate recommendations",
)
async def analyze_adaptive_state(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> AdaptiveDashboardResponse:
    return await AdaptiveService(db).analyze_workspace(
        workspace_id=ctx.workspace.id,
        user_id=ctx.user.id,
    )


@router.get(
    "/dashboard",
    response_model=AdaptiveDashboardResponse,
    summary="Get full adaptive learning dashboard (gaps, recommendations, dynamic learning path)",
)
async def get_adaptive_dashboard(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> AdaptiveDashboardResponse:
    return await AdaptiveService(db).get_dashboard(
        workspace_id=ctx.workspace.id,
        user_id=ctx.user.id,
    )


@router.patch(
    "/recommendations/{recommendation_id}",
    response_model=LearningRecommendationResponse,
    summary="Mark a learning recommendation as completed or dismissed",
)
async def update_recommendation(
    recommendation_id: uuid.UUID,
    payload: RecommendationStatusUpdateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> LearningRecommendationResponse:
    return await AdaptiveService(db).update_recommendation_status(
        workspace_id=ctx.workspace.id,
        user_id=ctx.user.id,
        recommendation_id=recommendation_id,
        new_status=payload.status,
    )

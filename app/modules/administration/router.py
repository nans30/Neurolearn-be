from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.administration.schemas import (
    AdminWorkspaceOverviewResponse,
    AuditLogResponse,
    EvaluationRunCreateRequest,
    EvaluationRunResponse,
)
from app.modules.administration.service import AdministrationService
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access

router = APIRouter(prefix="/admin", tags=["Administration"])


@router.get(
    "/workspaces/{workspace_id}/overview",
    response_model=AdminWorkspaceOverviewResponse,
    summary="Get AI infrastructure, usage, background jobs, evaluations, and audit logs",
)
async def get_admin_overview(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> AdminWorkspaceOverviewResponse:
    return await AdministrationService(db).get_workspace_overview(workspace_id=ctx.workspace.id)


@router.post(
    "/workspaces/{workspace_id}/evaluations/run",
    response_model=EvaluationRunResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Run a deterministic quality evaluation over workspace data",
)
async def run_workspace_evaluation(
    payload: EvaluationRunCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> EvaluationRunResponse:
    return await AdministrationService(db).run_evaluation(
        workspace_id=ctx.workspace.id,
        actor_user_id=ctx.user.id,
        payload=payload,
    )


@router.get(
    "/workspaces/{workspace_id}/audit-logs",
    response_model=list[AuditLogResponse],
    summary="List recent workspace audit logs",
)
async def list_workspace_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    ctx: WorkspaceContext = Depends(require_workspace_access("owner")),
    db: AsyncSession = Depends(get_db),
) -> list[AuditLogResponse]:
    return await AdministrationService(db).list_audit_logs(
        workspace_id=ctx.workspace.id,
        limit=limit,
    )

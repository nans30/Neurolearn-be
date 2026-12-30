import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.exams.schemas import (
    ExamBlueprintCreateRequest,
    ExamBlueprintResponse,
    ExamResultResponse,
    ExamSessionStartResponse,
    ExamSessionSummaryResponse,
    ExamSubmitRequest,
)
from app.modules.exams.service import ExamService
from app.modules.users.models import User
from app.modules.workspaces.dependencies import (
    WorkspaceContext,
    require_workspace_access,
    verify_workspace_membership,
)

router = APIRouter(prefix="/exams", tags=["Exam Intelligence"])


@router.get(
    "/workspaces/{workspace_id}/blueprints",
    response_model=list[ExamBlueprintResponse],
    summary="List exam blueprints in a workspace",
)
async def list_blueprints(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[ExamBlueprintResponse]:
    return await ExamService(db).list_blueprints(workspace_id=ctx.workspace.id)


@router.post(
    "/workspaces/{workspace_id}/blueprints",
    response_model=ExamBlueprintResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an exam blueprint",
)
async def create_blueprint(
    payload: ExamBlueprintCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> ExamBlueprintResponse:
    return await ExamService(db).create_blueprint(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        payload=payload,
    )


@router.post(
    "/blueprints/{blueprint_id}/start",
    response_model=ExamSessionStartResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Start a timed exam session from a blueprint",
)
async def start_exam_session(
    blueprint_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ExamSessionStartResponse:
    svc = ExamService(db)
    bp = await svc.get_blueprint_model(blueprint_id=blueprint_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=bp.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor", "viewer"),
    )
    return await svc.start_session(blueprint=bp, actor=current_user)


@router.post(
    "/sessions/{session_id}/submit",
    response_model=ExamResultResponse,
    summary="Submit and grade a timed exam session (immutable once finalized)",
)
async def submit_exam_session(
    session_id: uuid.UUID,
    payload: ExamSubmitRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ExamResultResponse:
    svc = ExamService(db)
    session = await svc.get_session_model(session_id=session_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=session.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor", "viewer"),
    )
    return await svc.submit_session(session=session, actor=current_user, payload=payload)


@router.get(
    "/sessions/{session_id}/result",
    response_model=ExamResultResponse,
    summary="Get graded exam result and readiness report",
)
async def get_exam_result(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ExamResultResponse:
    svc = ExamService(db)
    session = await svc.get_session_model(session_id=session_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=session.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor", "viewer"),
    )
    return await svc.get_result(session_id=session.id)


@router.get(
    "/workspaces/{workspace_id}/sessions",
    response_model=list[ExamSessionSummaryResponse],
    summary="List recent exam sessions and scores for the current user",
)
async def list_exam_sessions(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[ExamSessionSummaryResponse]:
    return await ExamService(db).list_sessions(
        workspace_id=ctx.workspace.id,
        user_id=ctx.user.id,
    )

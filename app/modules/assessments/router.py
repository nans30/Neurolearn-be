import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.assessments.schemas import (
    AttemptResultResponse,
    AttemptStartResponse,
    AttemptSubmitRequest,
    QuizCreateRequest,
    QuizDetailResponse,
    QuizSummaryResponse,
)
from app.modules.assessments.service import AssessmentService
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access

router = APIRouter(
    prefix="/workspaces/{workspace_id}/assessments",
    tags=["Quizzes & Assessments"],
)


@router.post(
    "/quizzes",
    response_model=QuizDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a manual or concept-grounded auto-generated quiz",
)
async def create_quiz(
    payload: QuizCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> QuizDetailResponse:
    return await AssessmentService(db).create_quiz(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        payload=payload,
    )


@router.get(
    "/quizzes",
    response_model=list[QuizSummaryResponse],
    summary="List quizzes in a workspace",
)
async def list_quizzes(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[QuizSummaryResponse]:
    return await AssessmentService(db).list_quizzes(ctx.workspace.id)


@router.get(
    "/quizzes/{quiz_id}",
    response_model=QuizDetailResponse,
    summary="Get quiz questions for taking an assessment",
)
async def get_quiz(
    quiz_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> QuizDetailResponse:
    return await AssessmentService(db).get_quiz_detail(
        workspace_id=ctx.workspace.id,
        quiz_id=quiz_id,
    )


@router.delete(
    "/quizzes/{quiz_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a quiz",
)
async def delete_quiz(
    quiz_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await AssessmentService(db).delete_quiz(workspace_id=ctx.workspace.id, quiz_id=quiz_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/quizzes/{quiz_id}/attempts",
    response_model=AttemptStartResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Start a new quiz attempt",
)
async def start_attempt(
    quiz_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> AttemptStartResponse:
    return await AssessmentService(db).start_attempt(
        workspace_id=ctx.workspace.id,
        quiz_id=quiz_id,
        user=ctx.user,
    )


@router.post(
    "/attempts/{attempt_id}/submit",
    response_model=AttemptResultResponse,
    summary="Submit and finalize a quiz attempt, compute deterministic scores, and update mastery",
)
async def submit_attempt(
    attempt_id: uuid.UUID,
    payload: AttemptSubmitRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> AttemptResultResponse:
    return await AssessmentService(db).submit_attempt(
        workspace_id=ctx.workspace.id,
        attempt_id=attempt_id,
        user=ctx.user,
        payload=payload,
    )


@router.get(
    "/quizzes/{quiz_id}/attempts",
    response_model=list[AttemptResultResponse],
    summary="List user's finalized and in-progress attempts for a quiz",
)
async def list_attempts(
    quiz_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[AttemptResultResponse]:
    return await AssessmentService(db).list_attempts(
        workspace_id=ctx.workspace.id,
        quiz_id=quiz_id,
        user=ctx.user,
    )

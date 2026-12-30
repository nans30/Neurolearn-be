import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.planner.schemas import (
    AvailabilitySlotResponse,
    AvailabilityUpdateRequest,
    RescheduleResponse,
    ScheduleGenerateRequest,
    ScheduleGenerateResponse,
    StudyGoalCreateRequest,
    StudyGoalResponse,
    StudyTaskResponse,
    TaskCompleteRequest,
)
from app.modules.planner.service import PlannerService
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access

router = APIRouter(
    prefix="/workspaces/{workspace_id}/planner",
    tags=["Intelligent Study Planner"],
)


@router.post(
    "/goals",
    response_model=StudyGoalResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a study goal with deadline and priority",
)
async def create_goal(
    payload: StudyGoalCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> StudyGoalResponse:
    return await PlannerService(db).create_goal(
        workspace_id=ctx.workspace.id,
        user=ctx.user,
        payload=payload,
    )


@router.get(
    "/goals",
    response_model=list[StudyGoalResponse],
    summary="List study goals in a workspace",
)
async def list_goals(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[StudyGoalResponse]:
    return await PlannerService(db).list_goals(
        workspace_id=ctx.workspace.id,
        user=ctx.user,
    )


@router.delete(
    "/goals/{goal_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a study goal",
)
async def delete_goal(
    goal_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await PlannerService(db).delete_goal(
        workspace_id=ctx.workspace.id,
        user=ctx.user,
        goal_id=goal_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/availability",
    response_model=list[AvailabilitySlotResponse],
    summary="Get user's 7-day weekly study availability",
)
async def get_availability(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[AvailabilitySlotResponse]:
    return await PlannerService(db).get_availability(ctx.user)


@router.put(
    "/availability",
    response_model=list[AvailabilitySlotResponse],
    summary="Update user's weekly study availability",
)
async def update_availability(
    payload: AvailabilityUpdateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[AvailabilitySlotResponse]:
    return await PlannerService(db).update_availability(ctx.user, payload)


@router.post(
    "/generate",
    response_model=ScheduleGenerateResponse,
    summary="Generate deterministic study schedule from goals, gaps, due cards, and availability",
)
async def generate_schedule(
    payload: ScheduleGenerateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> ScheduleGenerateResponse:
    return await PlannerService(db).generate_schedule(
        workspace_id=ctx.workspace.id,
        user=ctx.user,
        payload=payload,
    )


@router.post(
    "/reschedule",
    response_model=RescheduleResponse,
    summary="Deterministically reschedule missed/overdue study tasks",
)
async def reschedule_missed(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> RescheduleResponse:
    return await PlannerService(db).reschedule_missed_tasks(
        workspace_id=ctx.workspace.id,
        user=ctx.user,
    )


@router.get(
    "/tasks",
    response_model=list[StudyTaskResponse],
    summary="List scheduled daily and weekly study tasks",
)
async def list_tasks(
    status_filter: str | None = Query(default=None, alias="status"),
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[StudyTaskResponse]:
    return await PlannerService(db).list_tasks(
        workspace_id=ctx.workspace.id,
        user=ctx.user,
        status_filter=status_filter,
    )


@router.patch(
    "/tasks/{task_id}/complete",
    response_model=StudyTaskResponse,
    summary="Mark a study task completed and record a real study session",
)
async def complete_task(
    task_id: uuid.UUID,
    payload: TaskCompleteRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> StudyTaskResponse:
    return await PlannerService(db).complete_task(
        workspace_id=ctx.workspace.id,
        user=ctx.user,
        task_id=task_id,
        payload=payload,
    )

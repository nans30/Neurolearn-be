import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.generation.schemas import (
    GenerationCreateRequest,
    LearningMaterialResponse,
    LearningMaterialUpdateRequest,
    MaterialType,
)
from app.modules.generation.service import GenerationService
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access
from app.shared.schemas import PaginatedResponse

router = APIRouter(
    prefix="/workspaces/{workspace_id}/generations",
    tags=["AI Learning Generator"],
)


@router.post(
    "",
    response_model=LearningMaterialResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate source-grounded learning materials (summary, notes, flashcards, quiz)",
)
async def create_generation(
    payload: GenerationCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> LearningMaterialResponse:
    return await GenerationService(db).generate_material(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        payload=payload,
    )


@router.get(
    "/materials",
    response_model=PaginatedResponse[LearningMaterialResponse],
    summary="List generated learning materials in a workspace",
)
async def list_materials(
    material_type: MaterialType | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[LearningMaterialResponse]:
    return await GenerationService(db).list_materials(
        workspace_id=ctx.workspace.id,
        material_type=material_type,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/materials/{material_id}",
    response_model=LearningMaterialResponse,
    summary="Get a single learning material with citations and structured data",
)
async def get_material(
    material_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> LearningMaterialResponse:
    return await GenerationService(db).get_material(
        workspace_id=ctx.workspace.id,
        material_id=material_id,
    )


@router.patch(
    "/materials/{material_id}",
    response_model=LearningMaterialResponse,
    summary="Edit generated learning material title, markdown, or structured items",
)
async def update_material(
    material_id: uuid.UUID,
    payload: LearningMaterialUpdateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> LearningMaterialResponse:
    return await GenerationService(db).update_material(
        workspace_id=ctx.workspace.id,
        material_id=material_id,
        payload=payload,
    )


@router.delete(
    "/materials/{material_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a learning material",
)
async def delete_material(
    material_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await GenerationService(db).delete_material(
        workspace_id=ctx.workspace.id,
        material_id=material_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

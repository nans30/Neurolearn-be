import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.documents.schemas import (
    BatchUploadResponse,
    DocumentDetailResponse,
    DocumentResponse,
    DocumentSourceType,
    DocumentStatus,
    ManualTextIngestRequest,
    UrlIngestRequest,
)
from app.modules.documents.service import DocumentService
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access
from app.shared.schemas import PaginatedResponse

router = APIRouter(prefix="/workspaces/{workspace_id}/documents", tags=["Documents"])


@router.post(
    "/upload",
    response_model=BatchUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload one or more learning documents into a workspace",
)
async def upload_documents(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> BatchUploadResponse:
    return await DocumentService(db).upload_files(
        workspace=ctx.workspace,
        actor=ctx.user,
        files=files,
        background_tasks=background_tasks,
    )


@router.post(
    "/text",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest manual text learning material into a workspace",
)
async def ingest_manual_text(
    payload: ManualTextIngestRequest,
    background_tasks: BackgroundTasks,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> DocumentResponse:
    return await DocumentService(db).ingest_manual_text(
        workspace=ctx.workspace,
        actor=ctx.user,
        payload=payload,
        background_tasks=background_tasks,
    )


@router.post(
    "/url",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a YouTube URL for asynchronous ingestion",
)
async def ingest_youtube_url(
    payload: UrlIngestRequest,
    background_tasks: BackgroundTasks,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> DocumentResponse:
    return await DocumentService(db).ingest_youtube_url(
        workspace=ctx.workspace,
        actor=ctx.user,
        payload=payload,
        background_tasks=background_tasks,
    )


@router.get(
    "",
    response_model=PaginatedResponse[DocumentResponse],
    summary="List documents inside a workspace",
)
async def list_documents(
    status_filter: DocumentStatus | None = Query(default=None, alias="status"),
    source_type: DocumentSourceType | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[DocumentResponse]:
    return await DocumentService(db).list_documents(
        workspace=ctx.workspace,
        status_filter=status_filter,
        source_type=source_type,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{document_id}",
    response_model=DocumentDetailResponse,
    summary="Get document details, extracted preview, and background jobs",
)
async def get_document(
    document_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> DocumentDetailResponse:
    return await DocumentService(db).get_document_detail(
        workspace=ctx.workspace,
        document_id=document_id,
    )


@router.post(
    "/{document_id}/retry",
    response_model=DocumentResponse,
    summary="Retry processing for a failed document",
)
async def retry_document(
    document_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> DocumentResponse:
    return await DocumentService(db).retry_document(
        workspace=ctx.workspace,
        actor=ctx.user,
        document_id=document_id,
        background_tasks=background_tasks,
    )


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a document, its versions, and stored object",
)
async def delete_document(
    document_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await DocumentService(db).delete_document(
        workspace=ctx.workspace,
        actor=ctx.user,
        document_id=document_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

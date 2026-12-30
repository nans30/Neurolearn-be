from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.knowledge.schemas import (
    KnowledgeGraphResponse,
    KnowledgeOverviewResponse,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    ReindexResponse,
)
from app.modules.knowledge.service import KnowledgeService
from app.modules.workspaces.dependencies import WorkspaceContext, require_workspace_access

router = APIRouter(prefix="/workspaces/{workspace_id}/knowledge", tags=["Knowledge Engine & RAG"])


@router.get(
    "/overview",
    response_model=KnowledgeOverviewResponse,
    summary="Get workspace knowledge context version, chunk/concept counts, and top topics",
)
async def get_knowledge_overview(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> KnowledgeOverviewResponse:
    return await KnowledgeService(db).get_overview(ctx.workspace.id)


@router.post(
    "/search",
    response_model=KnowledgeSearchResponse,
    summary="Run workspace-isolated hybrid RAG retrieval (pgvector + FTS + reranking)",
)
async def search_knowledge(
    payload: KnowledgeSearchRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> KnowledgeSearchResponse:
    return await KnowledgeService(db).search(workspace_id=ctx.workspace.id, payload=payload)


@router.get(
    "/graph",
    response_model=KnowledgeGraphResponse,
    summary="Get extracted workspace concepts, topics, and concept relations",
)
async def get_knowledge_graph(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> KnowledgeGraphResponse:
    return await KnowledgeService(db).get_graph(ctx.workspace.id)


@router.post(
    "/reindex",
    response_model=ReindexResponse,
    summary="Rebuild chunks, embeddings, and concept graph for all completed workspace documents",
)
async def reindex_knowledge(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> ReindexResponse:
    return await KnowledgeService(db).reindex_workspace(ctx.workspace.id)

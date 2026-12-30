import os
import uuid

import httpx
import pytest
from app.core.config import get_settings
from app.core.database import get_session_factory
from app.integrations.ai.embeddings import get_embedding_provider
from app.modules.users.models import User
from sqlalchemy import delete


@pytest.mark.asyncio
async def test_knowledge_hybrid_rag_citations_graph_and_workspace_isolation(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INGESTION_EXECUTION_MODE", "background")
    monkeypatch.setenv("AI_EMBEDDING_PROVIDER", "local_hash")
    get_settings.cache_clear()
    get_embedding_provider.cache_clear()

    email = f"raguser.{uuid.uuid4().hex[:8]}@neurolearn.dev"
    try:
        reg = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "Password123!", "full_name": "RAG Researcher"},
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['tokens']['access_token']}"}

        # Create two independent workspaces for the SAME user to prove strict workspace isolation
        ws_cs = await client.post(
            "/api/v1/workspaces",
            headers=headers,
            json={"name": "Algorithms Course", "category": "computer_science", "color": "blue"},
        )
        ws_bio = await client.post(
            "/api/v1/workspaces",
            headers=headers,
            json={"name": "Cell Biology", "category": "science", "color": "emerald"},
        )
        assert ws_cs.status_code == 201 and ws_bio.status_code == 201
        cs_id = ws_cs.json()["id"]
        bio_id = ws_bio.json()["id"]

        # Ingest CS documents into Workspace A
        doc_dijkstra = await client.post(
            f"/api/v1/workspaces/{cs_id}/documents/text",
            headers=headers,
            json={
                "title": "Shortest Path Algorithms",
                "content": (
                    "Dijkstra Algorithm is a greedy graph traversal method for finding shortest "
                    "paths from a source vertex when all edge weights are non-negative.\n\n"
                    "Priority Queue is an abstract data structure often implemented with a Binary "
                    "Heap to extract the minimum distance vertex in logarithmic time."
                ),
            },
        )
        doc_dp = await client.post(
            f"/api/v1/workspaces/{cs_id}/documents/text",
            headers=headers,
            json={
                "title": "Dynamic Programming Foundations",
                "content": (
                    "Dynamic Programming is an optimization paradigm that solves overlapping "
                    "subproblems and stores intermediate results via Memoization or Tabulation."
                ),
            },
        )
        assert doc_dijkstra.status_code == 201 and doc_dp.status_code == 201
        dijkstra_id = doc_dijkstra.json()["id"]

        # Ingest Biology document into Workspace B
        doc_bio = await client.post(
            f"/api/v1/workspaces/{bio_id}/documents/text",
            headers=headers,
            json={
                "title": "Cellular Respiration",
                "content": (
                    "Mitochondria is the powerhouse organelle responsible for ATP synthesis "
                    "through oxidative phosphorylation and the citric acid cycle."
                ),
            },
        )
        assert doc_bio.status_code == 201

        # 1. Overview reflects indexed chunks, concepts, and version bump
        overview = await client.get(
            f"/api/v1/workspaces/{cs_id}/knowledge/overview",
            headers=headers,
        )
        assert overview.status_code == 200
        ov_body = overview.json()
        assert ov_body["context"]["chunk_count"] >= 2
        assert ov_body["context"]["concept_count"] >= 2
        assert ov_body["context"]["version"] >= 2
        initial_version = ov_body["context"]["version"]

        # 2. Hybrid RAG search retrieves Dijkstra document with verifiable citations
        search = await client.post(
            f"/api/v1/workspaces/{cs_id}/knowledge/search",
            headers=headers,
            json={"query": "Dijkstra shortest paths non-negative weights", "mode": "hybrid"},
        )
        assert search.status_code == 200
        s_body = search.json()
        assert s_body["total_hits"] >= 1
        top_hit = s_body["hits"][0]
        assert top_hit["citation"]["document_id"] == dijkstra_id
        assert top_hit["citation"]["document_title"] == "Shortest Path Algorithms"
        assert top_hit["citation"]["page_number"] == 1
        assert top_hit["citation"]["source_version"] == 1
        assert top_hit["scores"]["rerank_score"] > 0

        # 3. Vector-only and Full-Text-only modes also work cleanly
        vec_only = await client.post(
            f"/api/v1/workspaces/{cs_id}/knowledge/search",
            headers=headers,
            json={"query": "Memoization overlapping subproblems", "mode": "vector"},
        )
        assert vec_only.status_code == 200 and vec_only.json()["total_hits"] >= 1

        fts_only = await client.post(
            f"/api/v1/workspaces/{cs_id}/knowledge/search",
            headers=headers,
            json={"query": "Priority Queue Binary Heap", "mode": "fulltext"},
        )
        assert fts_only.status_code == 200 and fts_only.json()["total_hits"] >= 1

        # 4. Strict workspace isolation: Biology content NEVER leaks into CS workspace search
        leak_check = await client.post(
            f"/api/v1/workspaces/{cs_id}/knowledge/search",
            headers=headers,
            json={"query": "Mitochondria oxidative phosphorylation", "mode": "fulltext"},
        )
        assert leak_check.status_code == 200
        assert leak_check.json()["total_hits"] == 0

        # 5. Knowledge Graph exposes extracted concepts & co-occurrence relations
        graph = await client.get(
            f"/api/v1/workspaces/{cs_id}/knowledge/graph",
            headers=headers,
        )
        assert graph.status_code == 200
        g_body = graph.json()
        assert len(g_body["nodes"]) >= 2
        assert len(g_body["edges"]) >= 1

        # 6. Deleting a document cleans up its chunks and bumps context version
        del_res = await client.delete(
            f"/api/v1/workspaces/{cs_id}/documents/{dijkstra_id}",
            headers=headers,
        )
        assert del_res.status_code == 204

        after_del = await client.get(
            f"/api/v1/workspaces/{cs_id}/knowledge/overview",
            headers=headers,
        )
        assert after_del.json()["context"]["version"] > initial_version
        after_search = await client.post(
            f"/api/v1/workspaces/{cs_id}/knowledge/search",
            headers=headers,
            json={"query": "Dijkstra", "mode": "fulltext"},
        )
        assert after_search.json()["total_hits"] == 0

        # 7. Workspace Reindex rebuilds remaining documents cleanly
        reindex = await client.post(
            f"/api/v1/workspaces/{cs_id}/knowledge/reindex",
            headers=headers,
        )
        assert reindex.status_code == 200
        assert reindex.json()["documents_indexed"] == 1
        assert reindex.json()["total_chunks"] >= 1
    finally:
        os.environ.pop("INGESTION_EXECUTION_MODE", None)
        os.environ.pop("AI_EMBEDDING_PROVIDER", None)
        get_settings.cache_clear()
        get_embedding_provider.cache_clear()
        session_factory = get_session_factory()
        async with session_factory() as db:
            await db.execute(delete(User).where(User.email == email))
            await db.commit()

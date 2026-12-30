import re
import uuid
from datetime import UTC, datetime
from time import perf_counter

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.integrations.ai.embeddings import get_embedding_provider
from app.modules.documents.models import Document, DocumentVersion
from app.modules.knowledge.chunking import chunk_sections
from app.modules.knowledge.extractor import extract_concepts_and_relations, slugify_concept
from app.modules.knowledge.models import (
    Concept,
    ConceptRelation,
    DocumentChunk,
    KnowledgeContext,
    Topic,
)
from app.modules.knowledge.schemas import (
    CitationResponse,
    ConceptRelationResponse,
    ConceptResponse,
    KnowledgeContextResponse,
    KnowledgeGraphResponse,
    KnowledgeOverviewResponse,
    KnowledgeSearchHit,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    ReindexResponse,
    RetrievalScoreBreakdown,
    TopicResponse,
)

QUERY_TOKEN_RE = re.compile(r"[a-z0-9]{2,}", re.IGNORECASE)


def _compute_rerank_boost(query: str, content: str, section_title: str | None) -> float:
    """Deterministic lexical coverage, phrase proximity, and heading alignment rerank signal."""
    q_low = query.strip().lower()
    c_low = content.lower()
    tokens = list(dict.fromkeys(QUERY_TOKEN_RE.findall(q_low)))
    if not tokens:
        return 0.0

    matched = sum(1 for tok in tokens if tok in c_low)
    coverage = matched / len(tokens)
    phrase_bonus = 0.25 if len(q_low) >= 4 and q_low in c_low else 0.0
    heading_bonus = 0.0
    if section_title:
        s_low = section_title.lower()
        heading_hits = sum(1 for tok in tokens if tok in s_low)
        heading_bonus = 0.15 * (heading_hits / len(tokens))

    return min(1.0, round(0.6 * coverage + phrase_bonus + heading_bonus, 4))


def _make_excerpt(content: str, query: str, max_len: int = 360) -> str:
    if len(content) <= max_len:
        return content
    q_tokens = QUERY_TOKEN_RE.findall(query.lower())
    low = content.lower()
    best_pos = 0
    for tok in q_tokens:
        idx = low.find(tok)
        if idx != -1:
            best_pos = max(0, idx - 80)
            break
    snippet = content[best_pos : best_pos + max_len].strip()
    if best_pos > 0:
        snippet = f"...{snippet}"
    if best_pos + max_len < len(content):
        snippet = f"{snippet}..."
    return snippet


class KnowledgeService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.settings = get_settings()

    async def get_or_create_context(self, workspace_id: uuid.UUID) -> KnowledgeContext:
        ctx = (
            await self.db.execute(
                select(KnowledgeContext).where(KnowledgeContext.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if ctx is None:
            ctx = KnowledgeContext(
                workspace_id=workspace_id,
                version=1,
                chunk_count=0,
                concept_count=0,
                embedding_model=self.settings.AI_EMBEDDING_MODEL,
                embedding_dimensions=self.settings.AI_EMBEDDING_DIMENSIONS,
            )
            self.db.add(ctx)
            await self.db.flush()
        return ctx

    async def sync_context_counts(
        self,
        workspace_id: uuid.UUID,
        *,
        bump_version: bool = True,
    ) -> KnowledgeContext:
        ctx = await self.get_or_create_context(workspace_id)
        chunk_count = int(
            (
                await self.db.execute(
                    select(func.count(DocumentChunk.id)).where(
                        DocumentChunk.workspace_id == workspace_id
                    )
                )
            ).scalar()
            or 0
        )
        concept_count = int(
            (
                await self.db.execute(
                    select(func.count(Concept.id)).where(Concept.workspace_id == workspace_id)
                )
            ).scalar()
            or 0
        )
        ctx.chunk_count = chunk_count
        ctx.concept_count = concept_count
        ctx.embedding_model = self.settings.AI_EMBEDDING_MODEL
        ctx.embedding_dimensions = self.settings.AI_EMBEDDING_DIMENSIONS
        ctx.last_indexed_at = datetime.now(UTC)
        if bump_version:
            ctx.version += 1
        await self.db.flush()
        return ctx

    async def index_document_version(
        self,
        *,
        document: Document,
        version: DocumentVersion,
    ) -> tuple[int, int]:
        """Chunk, embed, store vectors, extract concepts/relations, and bump context version."""
        # Idempotent replace of chunks for this document
        await self.db.execute(
            delete(DocumentChunk).where(
                DocumentChunk.workspace_id == document.workspace_id,
                DocumentChunk.document_id == document.id,
            )
        )

        drafts = chunk_sections(
            version.extracted_sections or [],
            fallback_text=version.extracted_text,
            chunk_size=self.settings.RAG_CHUNK_SIZE,
            chunk_overlap=self.settings.RAG_CHUNK_OVERLAP,
        )
        if not drafts:
            await self.sync_context_counts(document.workspace_id, bump_version=True)
            return 0, 0

        embedder = get_embedding_provider()
        vectors = await embedder.embed_texts([d.content for d in drafts])

        chunk_records: list[DocumentChunk] = []
        chunk_id_by_idx: dict[int, uuid.UUID] = {}
        for draft, vec in zip(drafts, vectors, strict=True):
            chunk = DocumentChunk(
                id=uuid.uuid4(),
                workspace_id=document.workspace_id,
                document_id=document.id,
                document_version_id=version.id,
                chunk_index=draft.chunk_index,
                page_number=draft.page_number,
                section_title=draft.section_title,
                source_version=version.version_number,
                content=draft.content,
                token_estimate=draft.token_estimate,
                embedding=vec,
                chunk_metadata={
                    "document_title": document.title,
                    "embedding_provider": self.settings.AI_EMBEDDING_PROVIDER,
                    "embedding_model": self.settings.AI_EMBEDDING_MODEL,
                },
            )
            self.db.add(chunk)
            chunk_records.append(chunk)
            chunk_id_by_idx[draft.chunk_index] = chunk.id

        await self.db.flush()

        # Extract topic, concepts, and co-occurrence relations
        topic_name, concept_drafts, relation_drafts = extract_concepts_and_relations(
            document_title=document.title,
            chunks=[(d.chunk_index, d.section_title, d.content) for d in drafts],
        )

        topic_slug = slugify_concept(topic_name)
        topic = (
            await self.db.execute(
                select(Topic).where(
                    Topic.workspace_id == document.workspace_id,
                    Topic.slug == topic_slug,
                )
            )
        ).scalar_one_or_none()
        if topic is None:
            topic = Topic(
                workspace_id=document.workspace_id,
                name=topic_name,
                slug=topic_slug,
                description=f"Knowledge topic derived from '{document.title}'.",
                document_count=1,
            )
            self.db.add(topic)
            await self.db.flush()

        concept_by_slug: dict[str, Concept] = {}
        for cd in concept_drafts:
            existing = (
                await self.db.execute(
                    select(Concept).where(
                        Concept.workspace_id == document.workspace_id,
                        Concept.slug == cd.slug,
                    )
                )
            ).scalar_one_or_none()
            linked_chunk_ids = [
                str(chunk_id_by_idx[idx]) for idx in cd.chunk_indices if idx in chunk_id_by_idx
            ]
            if existing is None:
                concept = Concept(
                    workspace_id=document.workspace_id,
                    topic_id=topic.id,
                    document_id=document.id,
                    name=cd.name,
                    slug=cd.slug,
                    definition=cd.definition,
                    importance_score=cd.importance_score,
                    mention_count=cd.mention_count,
                    source_chunk_ids=linked_chunk_ids,
                )
                self.db.add(concept)
                await self.db.flush()
                concept_by_slug[cd.slug] = concept
            else:
                if cd.definition and not existing.definition:
                    existing.definition = cd.definition
                existing.mention_count = max(existing.mention_count, cd.mention_count)
                existing.importance_score = max(existing.importance_score, cd.importance_score)
                merged_ids = list(
                    dict.fromkeys([*(existing.source_chunk_ids or []), *linked_chunk_ids])
                )
                existing.source_chunk_ids = merged_ids[:20]
                concept_by_slug[cd.slug] = existing

        for rd in relation_drafts:
            src = concept_by_slug.get(rd.source_slug)
            tgt = concept_by_slug.get(rd.target_slug)
            if src is None or tgt is None or src.id == tgt.id:
                continue
            existing_rel = (
                await self.db.execute(
                    select(ConceptRelation).where(
                        ConceptRelation.workspace_id == document.workspace_id,
                        ConceptRelation.source_concept_id == src.id,
                        ConceptRelation.target_concept_id == tgt.id,
                        ConceptRelation.relation_type == rd.relation_type,
                    )
                )
            ).scalar_one_or_none()
            if existing_rel is None:
                ev_chunk_id = (
                    chunk_id_by_idx.get(rd.evidence_chunk_index)
                    if rd.evidence_chunk_index is not None
                    else None
                )
                self.db.add(
                    ConceptRelation(
                        workspace_id=document.workspace_id,
                        source_concept_id=src.id,
                        target_concept_id=tgt.id,
                        relation_type=rd.relation_type,
                        weight=rd.weight,
                        evidence_chunk_id=ev_chunk_id,
                    )
                )
            else:
                existing_rel.weight = max(existing_rel.weight, rd.weight)

        await self.db.flush()
        await self.sync_context_counts(document.workspace_id, bump_version=True)
        return len(chunk_records), len(concept_drafts)

    async def get_overview(self, workspace_id: uuid.UUID) -> KnowledgeOverviewResponse:
        ctx = await self.get_or_create_context(workspace_id)
        await self.db.commit()

        topics = list(
            (
                await self.db.execute(
                    select(Topic)
                    .where(Topic.workspace_id == workspace_id)
                    .order_by(Topic.updated_at.desc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        concepts = list(
            (
                await self.db.execute(
                    select(Concept)
                    .where(Concept.workspace_id == workspace_id)
                    .order_by(Concept.importance_score.desc(), Concept.mention_count.desc())
                    .limit(25)
                )
            )
            .scalars()
            .all()
        )
        return KnowledgeOverviewResponse(
            context=KnowledgeContextResponse.model_validate(ctx),
            topics=[TopicResponse.model_validate(t) for t in topics],
            top_concepts=[ConceptResponse.model_validate(c) for c in concepts],
        )

    async def get_graph(self, workspace_id: uuid.UUID) -> KnowledgeGraphResponse:
        ctx = await self.get_or_create_context(workspace_id)
        await self.db.commit()

        topics = list(
            (
                await self.db.execute(
                    select(Topic)
                    .where(Topic.workspace_id == workspace_id)
                    .order_by(Topic.name.asc())
                )
            )
            .scalars()
            .all()
        )
        nodes = list(
            (
                await self.db.execute(
                    select(Concept)
                    .where(Concept.workspace_id == workspace_id)
                    .order_by(Concept.importance_score.desc())
                    .limit(60)
                )
            )
            .scalars()
            .all()
        )
        node_ids = {n.id for n in nodes}
        edges_all = list(
            (
                await self.db.execute(
                    select(ConceptRelation)
                    .where(ConceptRelation.workspace_id == workspace_id)
                    .order_by(ConceptRelation.weight.desc())
                    .limit(120)
                )
            )
            .scalars()
            .all()
        )
        edges = [
            e
            for e in edges_all
            if e.source_concept_id in node_ids and e.target_concept_id in node_ids
        ]

        return KnowledgeGraphResponse(
            context_version=ctx.version,
            topics=[TopicResponse.model_validate(t) for t in topics],
            nodes=[ConceptResponse.model_validate(n) for n in nodes],
            edges=[ConceptRelationResponse.model_validate(e) for e in edges],
        )

    async def search(
        self,
        *,
        workspace_id: uuid.UUID,
        payload: KnowledgeSearchRequest,
    ) -> KnowledgeSearchResponse:
        """Workspace-isolated hybrid retrieval (pgvector cosine + PostgreSQL FTS RRF + rerank)."""
        started = perf_counter()
        ctx = await self.get_or_create_context(workspace_id)
        await self.db.commit()

        candidate_limit = max(payload.top_k * 4, 20)
        doc_filter = payload.document_ids or None

        vector_ranks: dict[uuid.UUID, tuple[int, float]] = {}
        fts_ranks: dict[uuid.UUID, tuple[int, float]] = {}
        chunk_rows: dict[uuid.UUID, tuple[DocumentChunk, str, str | None]] = {}

        # 1. Vector similarity retrieval via pgvector (<=> cosine distance), scoped by workspace_id
        if payload.mode in {"hybrid", "vector"}:
            embedder = get_embedding_provider()
            query_vec = (await embedder.embed_texts([payload.query]))[0]
            distance_expr = DocumentChunk.embedding.cosine_distance(query_vec)

            vec_stmt = (
                select(
                    DocumentChunk,
                    Document.title,
                    Document.original_filename,
                    (1.0 - distance_expr).label("vec_score"),
                )
                .join(Document, Document.id == DocumentChunk.document_id)
                .where(
                    DocumentChunk.workspace_id == workspace_id,
                    Document.deleted_at.is_(None),
                )
            )
            if doc_filter:
                vec_stmt = vec_stmt.where(DocumentChunk.document_id.in_(doc_filter))
            vec_stmt = vec_stmt.order_by(distance_expr.asc()).limit(candidate_limit)

            vec_results = (await self.db.execute(vec_stmt)).all()
            for rank, row in enumerate(vec_results, start=1):
                chunk, doc_title, orig_name, vec_score = row
                score_val = max(0.0, float(vec_score or 0.0))
                vector_ranks[chunk.id] = (rank, score_val)
                chunk_rows[chunk.id] = (chunk, str(doc_title), orig_name)

        # 2. PostgreSQL Full-Text Search (ts_rank_cd), strictly scoped by workspace_id
        if payload.mode in {"hybrid", "fulltext"}:
            ts_query = func.plainto_tsquery("simple", payload.query)
            fts_rank_expr = func.ts_rank_cd(DocumentChunk.search_vector, ts_query)

            fts_stmt = (
                select(
                    DocumentChunk,
                    Document.title,
                    Document.original_filename,
                    fts_rank_expr.label("fts_score"),
                )
                .join(Document, Document.id == DocumentChunk.document_id)
                .where(
                    DocumentChunk.workspace_id == workspace_id,
                    Document.deleted_at.is_(None),
                    text("document_chunks.search_vector @@ plainto_tsquery('simple', :q)"),
                )
                .params(q=payload.query)
            )
            if doc_filter:
                fts_stmt = fts_stmt.where(DocumentChunk.document_id.in_(doc_filter))
            fts_stmt = fts_stmt.order_by(fts_rank_expr.desc()).limit(candidate_limit)

            fts_results = (await self.db.execute(fts_stmt)).all()
            for rank, row in enumerate(fts_results, start=1):
                chunk, doc_title, orig_name, fts_score = row
                fts_ranks[chunk.id] = (rank, float(fts_score or 0.0))
                chunk_rows[chunk.id] = (chunk, str(doc_title), orig_name)

        # 3. Reciprocal Rank Fusion (RRF) + deterministic reranking
        rrf_k = 60.0
        scored_hits: list[KnowledgeSearchHit] = []
        for chunk_id, (chunk, doc_title, orig_name) in chunk_rows.items():
            vec_rank, vec_score = vector_ranks.get(chunk_id, (0, 0.0))
            fts_rank, fts_score = fts_ranks.get(chunk_id, (0, 0.0))

            rrf = 0.0
            if vec_rank > 0:
                rrf += 1.0 / (rrf_k + vec_rank)
            if fts_rank > 0:
                rrf += 1.0 / (rrf_k + fts_rank)

            # Normalize RRF into ~[0, 1] range
            hybrid_norm = min(1.0, rrf * (rrf_k + 1.0) / (2.0 if payload.mode == "hybrid" else 1.0))
            rerank_boost = _compute_rerank_boost(payload.query, chunk.content, chunk.section_title)

            if payload.mode == "vector":
                final_score = round(0.75 * vec_score + 0.25 * rerank_boost, 4)
            elif payload.mode == "fulltext":
                final_score = round(0.65 * min(1.0, fts_score * 5.0) + 0.35 * rerank_boost, 4)
            else:
                final_score = round(
                    0.45 * hybrid_norm + 0.25 * vec_score + 0.30 * rerank_boost,
                    4,
                )

            scored_hits.append(
                KnowledgeSearchHit(
                    chunk_id=chunk.id,
                    content=chunk.content,
                    excerpt=_make_excerpt(chunk.content, payload.query),
                    citation=CitationResponse(
                        document_id=chunk.document_id,
                        document_title=doc_title,
                        original_filename=orig_name,
                        chunk_id=chunk.id,
                        chunk_index=chunk.chunk_index,
                        page_number=chunk.page_number,
                        section_title=chunk.section_title,
                        source_version=chunk.source_version,
                    ),
                    scores=RetrievalScoreBreakdown(
                        vector_score=round(vec_score, 4),
                        fulltext_score=round(fts_score, 4),
                        hybrid_score=round(hybrid_norm, 4),
                        rerank_score=final_score,
                    ),
                )
            )

        scored_hits.sort(key=lambda h: h.scores.rerank_score, reverse=True)
        top_hits = scored_hits[: payload.top_k]
        latency_ms = round((perf_counter() - started) * 1000, 2)

        return KnowledgeSearchResponse(
            query=payload.query,
            mode=payload.mode,
            context_version=ctx.version,
            total_hits=len(top_hits),
            latency_ms=latency_ms,
            hits=top_hits,
        )

    async def reindex_workspace(self, workspace_id: uuid.UUID) -> ReindexResponse:
        """Rebuild chunks, embeddings, and concepts for all completed documents in a workspace."""
        await self.db.execute(
            delete(ConceptRelation).where(ConceptRelation.workspace_id == workspace_id)
        )
        await self.db.execute(delete(Concept).where(Concept.workspace_id == workspace_id))
        await self.db.execute(delete(Topic).where(Topic.workspace_id == workspace_id))
        await self.db.flush()

        docs = list(
            (
                await self.db.execute(
                    select(Document).where(
                        Document.workspace_id == workspace_id,
                        Document.status == "completed",
                        Document.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )

        indexed_docs = 0
        for doc in docs:
            latest_ver = (
                await self.db.execute(
                    select(DocumentVersion)
                    .where(DocumentVersion.document_id == doc.id)
                    .order_by(DocumentVersion.version_number.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest_ver is None:
                continue
            await self.index_document_version(document=doc, version=latest_ver)
            indexed_docs += 1

        ctx = await self.sync_context_counts(workspace_id, bump_version=True)
        await self.db.commit()

        return ReindexResponse(
            documents_indexed=indexed_docs,
            total_chunks=ctx.chunk_count,
            total_concepts=ctx.concept_count,
            context_version=ctx.version,
            embedding_model=ctx.embedding_model,
        )

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SearchMode = Literal["hybrid", "vector", "fulltext"]


class KnowledgeContextResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    version: int
    chunk_count: int
    concept_count: int
    embedding_model: str
    embedding_dimensions: int
    last_indexed_at: datetime | None = None


class TopicResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    slug: str
    description: str | None = None
    document_count: int


class ConceptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    topic_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    name: str
    slug: str
    definition: str | None = None
    importance_score: float
    mention_count: int
    source_chunk_ids: list[str]


class ConceptRelationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_concept_id: uuid.UUID
    target_concept_id: uuid.UUID
    relation_type: str
    weight: float
    evidence_chunk_id: uuid.UUID | None = None


class KnowledgeOverviewResponse(BaseModel):
    context: KnowledgeContextResponse
    topics: list[TopicResponse]
    top_concepts: list[ConceptResponse]


class KnowledgeGraphResponse(BaseModel):
    context_version: int
    topics: list[TopicResponse]
    nodes: list[ConceptResponse]
    edges: list[ConceptRelationResponse]


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    mode: SearchMode = "hybrid"
    top_k: int = Field(default=6, ge=1, le=20)
    document_ids: list[uuid.UUID] | None = None


class RetrievalScoreBreakdown(BaseModel):
    vector_score: float
    fulltext_score: float
    hybrid_score: float
    rerank_score: float


class CitationResponse(BaseModel):
    document_id: uuid.UUID
    document_title: str
    original_filename: str | None = None
    chunk_id: uuid.UUID
    chunk_index: int
    page_number: int | None = None
    section_title: str | None = None
    source_version: int


class KnowledgeSearchHit(BaseModel):
    chunk_id: uuid.UUID
    content: str
    excerpt: str
    citation: CitationResponse
    scores: RetrievalScoreBreakdown


class KnowledgeSearchResponse(BaseModel):
    query: str
    mode: SearchMode
    context_version: int
    total_hits: int
    latency_ms: float
    hits: list[KnowledgeSearchHit]


class ReindexResponse(BaseModel):
    documents_indexed: int
    total_chunks: int
    total_concepts: int
    context_version: int
    embedding_model: str

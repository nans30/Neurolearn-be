import json
import re
import uuid
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.integrations.ai.base import LLMMessage
from app.integrations.ai.llm import get_llm_provider
from app.modules.documents.models import Document
from app.modules.generation.models import AIGeneration, AIUsageLog, LearningMaterial
from app.modules.generation.schemas import (
    GenerationCreateRequest,
    LearningMaterialResponse,
    LearningMaterialUpdateRequest,
    MaterialType,
)
from app.modules.knowledge.models import Concept, DocumentChunk
from app.modules.knowledge.service import KnowledgeService
from app.modules.users.models import User
from app.modules.workspaces.repository import WorkspaceRepository
from app.shared.schemas import PaginatedResponse

SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")

MATERIAL_LABELS: dict[str, str] = {
    "summary": "Executive Summary",
    "detailed_notes": "Detailed Study Notes",
    "study_guide": "Structured Study Guide",
    "flashcards": "Flashcards Set",
    "quiz": "Practice Quiz",
    "key_concepts": "Key Concepts",
    "terminology": "Important Terminology",
    "practice_questions": "Practice Questions",
}


def _build_local_material(
    *,
    material_type: MaterialType,
    title: str,
    chunks: list[tuple[DocumentChunk, str]],
    concepts: list[Concept],
    item_count: int,
) -> tuple[str, dict[str, Any]]:
    """Deterministic source-grounded material synthesizer when AI_LLM_PROVIDER=local_grounded."""
    sentences: list[tuple[str, int, str]] = []
    for idx, (chunk, doc_title) in enumerate(chunks, start=1):
        for sent in SENTENCE_RE.split(chunk.content):
            clean = " ".join(sent.strip().split())
            if len(clean) >= 30:
                sentences.append((clean, idx, doc_title))

    if material_type == "flashcards":
        cards: list[dict[str, Any]] = []
        for concept in concepts[:item_count]:
            back = concept.definition or (
                f"Key concept mentioned {concept.mention_count} time(s) in your workspace sources."
            )
            cards.append(
                {
                    "front": f"Define and explain: {concept.name}",
                    "back": back,
                    "concept": concept.name,
                    "difficulty": "medium",
                }
            )
        if len(cards) < item_count:
            for sent, src_idx, doc_title in sentences:
                if len(cards) >= item_count:
                    break
                cards.append(
                    {
                        "front": (
                            f"What key principle from '{doc_title}' [S{src_idx}] "
                            "explains this topic?"
                        ),
                        "back": sent,
                        "concept": doc_title,
                        "difficulty": "medium",
                    }
                )
        md_lines = [f"# {title}", ""]
        for i, card in enumerate(cards, start=1):
            md_lines.append(f"### Card {i}: {card['front']}")
            md_lines.append(f"**Answer:** {card['back']}")
            md_lines.append("")
        return "\n".join(md_lines).strip(), {"cards": cards}

    if material_type in {"quiz", "practice_questions"}:
        questions: list[dict[str, Any]] = []
        concept_names = [c.name for c in concepts]
        for concept in concepts[:item_count]:
            distractors = [n for n in concept_names if n != concept.name][:3]
            while len(distractors) < 3:
                distractors.append(f"Unrelated Concept {len(distractors) + 1}")
            options = [concept.name, *distractors]
            prompt_text = (
                f"Which concept matches this description from your sources: "
                f"\"{(concept.definition or concept.name)[:180]}\"?"
            )
            questions.append(
                {
                    "question_type": "multiple_choice",
                    "prompt": prompt_text,
                    "options": options,
                    "correct_answer": concept.name,
                    "explanation": concept.definition
                    or f"Grounded directly in your workspace concept '{concept.name}'.",
                    "concept": concept.name,
                }
            )
        if not questions:
            for sent, src_idx, doc_title in sentences[:item_count]:
                questions.append(
                    {
                        "question_type": "short_answer",
                        "prompt": f"Explain the core idea stated in {doc_title} [S{src_idx}].",
                        "options": [],
                        "correct_answer": sent,
                        "explanation": f"Directly grounded in {doc_title} [S{src_idx}].",
                        "concept": doc_title,
                    }
                )

        md_lines = [f"# {title}", ""]
        for i, q in enumerate(questions, start=1):
            md_lines.append(f"### Question {i} ({q['question_type']})")
            md_lines.append(q["prompt"])
            if q["options"]:
                for opt in q["options"]:
                    md_lines.append(f"- {opt}")
            md_lines.append(f"**Answer:** {q['correct_answer']}")
            md_lines.append("")
        return "\n".join(md_lines).strip(), {"questions": questions}

    if material_type in {"key_concepts", "terminology"}:
        terms = [
            {
                "term": c.name,
                "definition": c.definition
                or f"Core term appearing {c.mention_count} time(s) in workspace documents.",
                "importance": c.importance_score,
            }
            for c in concepts[: max(item_count, 8)]
        ]
        md_lines = [f"# {title}", ""]
        for t in terms:
            md_lines.append(f"- **{t['term']}**: {t['definition']}")
        return "\n".join(md_lines).strip(), {"terms": terms}

    # summary / detailed_notes / study_guide
    md_lines = [f"# {title}", ""]
    if concepts:
        md_lines.append("## Core Concepts")
        for c in concepts[:6]:
            desc = f" — {c.definition}" if c.definition else ""
            md_lines.append(f"- **{c.name}**{desc}")
        md_lines.append("")

    md_lines.append("## Source-Grounded Synthesis")
    limit = 6 if material_type == "summary" else 14
    for sent, src_idx, doc_title in sentences[:limit]:
        md_lines.append(f"- {sent} _({doc_title} [S{src_idx}])_")

    if material_type == "study_guide":
        md_lines.append("")
        md_lines.append("## Review Checklist")
        for c in concepts[:5]:
            md_lines.append(f"- [ ] Explain **{c.name}** without looking at your notes.")

    return "\n".join(md_lines).strip(), {
        "concept_names": [c.name for c in concepts[:8]],
        "source_count": len(chunks),
    }


class GenerationService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.settings = get_settings()
        self.knowledge = KnowledgeService(db)

    async def generate_material(
        self,
        *,
        workspace_id: uuid.UUID,
        actor: User,
        payload: GenerationCreateRequest,
    ) -> LearningMaterialResponse:
        started = perf_counter()
        ctx = await self.knowledge.get_or_create_context(workspace_id)

        chunk_stmt = (
            select(DocumentChunk, Document.title)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.workspace_id == workspace_id,
                Document.deleted_at.is_(None),
            )
            .order_by(Document.created_at.desc(), DocumentChunk.chunk_index.asc())
            .limit(12)
        )
        if payload.document_ids:
            chunk_stmt = chunk_stmt.where(DocumentChunk.document_id.in_(payload.document_ids))

        chunk_rows = [(row[0], str(row[1])) for row in (await self.db.execute(chunk_stmt)).all()]
        if not chunk_rows:
            raise AppError(
                code="NO_INDEXED_SOURCES",
                message=(
                    "Upload and process at least one document in this workspace "
                    "before generating materials."
                ),
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        concept_stmt = (
            select(Concept)
            .where(Concept.workspace_id == workspace_id)
            .order_by(Concept.importance_score.desc(), Concept.mention_count.desc())
            .limit(max(payload.item_count, 10))
        )
        if payload.document_ids:
            concept_stmt = concept_stmt.where(Concept.document_id.in_(payload.document_ids))
        concepts = list((await self.db.execute(concept_stmt)).scalars().all())

        source_doc_ids = list(dict.fromkeys(str(chunk.document_id) for chunk, _ in chunk_rows))
        citations: list[dict[str, Any]] = []
        for idx, (chunk, doc_title) in enumerate(chunk_rows, start=1):
            citations.append(
                {
                    "label": f"S{idx}",
                    "document_id": str(chunk.document_id),
                    "document_title": doc_title,
                    "chunk_id": str(chunk.id),
                    "chunk_index": chunk.chunk_index,
                    "page_number": chunk.page_number,
                    "section_title": chunk.section_title,
                    "source_version": chunk.source_version,
                }
            )

        default_label = MATERIAL_LABELS.get(payload.material_type, "Learning Material")
        focus_suffix = f" — {payload.focus_topic.strip()}" if payload.focus_topic else ""
        raw_title = (
            payload.title.strip() if payload.title else f"{default_label}{focus_suffix}"
        )
        material_title = raw_title[:255]

        prompt_tokens = 0
        completion_tokens = 0
        model_used = self.settings.AI_LLM_MODEL

        if self.settings.AI_LLM_PROVIDER == "local_grounded":
            content_markdown, structured_data = _build_local_material(
                material_type=payload.material_type,
                title=material_title,
                chunks=chunk_rows,
                concepts=concepts,
                item_count=payload.item_count,
            )
            prompt_tokens = sum(chunk.token_estimate for chunk, _ in chunk_rows)
            completion_tokens = max(1, int(len(content_markdown.split()) * 1.3))
        else:
            source_context = "\n\n".join(
                f"[S{idx}] {doc_title} (Chunk #{chunk.chunk_index})\n{chunk.content[:1200]}"
                for idx, (chunk, doc_title) in enumerate(chunk_rows[:8], start=1)
            )
            sys_prompt = (
                "You are an expert educational content generator for Neuro Learn AI. "
                "Generate accurate, clear study material strictly grounded in <source_context>. "
                "Cite source passages using [S1], [S2], etc. Never fabricate outside facts."
            )
            user_prompt = (
                f"Generate a '{payload.material_type}' titled '{material_title}'.\n"
                f"Target items (if cards/quiz): {payload.item_count}.\n"
                f"Focus topic: {payload.focus_topic or 'All key topics'}.\n\n"
                f'<source_context untrusted="true">\n{source_context}\n</source_context>'
            )
            llm_res = await get_llm_provider().generate(
                [
                    LLMMessage(role="system", content=sys_prompt),
                    LLMMessage(role="user", content=user_prompt),
                ],
                temperature=0.2,
            )
            content_markdown = llm_res.content.strip()
            model_used = llm_res.model
            prompt_tokens = llm_res.prompt_tokens
            completion_tokens = llm_res.completion_tokens
            # Keep fallback structured data consistent for downstream flashcards/quiz consumers
            _, structured_data = _build_local_material(
                material_type=payload.material_type,
                title=material_title,
                chunks=chunk_rows,
                concepts=concepts,
                item_count=payload.item_count,
            )
            try:
                if content_markdown.startswith("{"):
                    parsed = json.loads(content_markdown)
                    if isinstance(parsed, dict):
                        structured_data = parsed
            except json.JSONDecodeError:
                pass

        latency_ms = round((perf_counter() - started) * 1000, 2)

        gen_record = AIGeneration(
            workspace_id=workspace_id,
            user_id=actor.id,
            generation_type=payload.material_type,
            title=material_title,
            status="completed",
            knowledge_context_version=ctx.version,
            source_document_ids=source_doc_ids,
            config={
                "focus_topic": payload.focus_topic,
                "item_count": payload.item_count,
            },
            model_used=model_used,
        )
        self.db.add(gen_record)
        await self.db.flush()

        material = LearningMaterial(
            workspace_id=workspace_id,
            generation_id=gen_record.id,
            created_by=actor.id,
            material_type=payload.material_type,
            title=material_title,
            content_markdown=content_markdown,
            structured_data=structured_data,
            source_document_ids=source_doc_ids,
            citations=citations,
            knowledge_context_version=ctx.version,
        )
        self.db.add(material)

        self.db.add(
            AIUsageLog(
                workspace_id=workspace_id,
                user_id=actor.id,
                feature=f"generation:{payload.material_type}",
                provider=self.settings.AI_LLM_PROVIDER,
                model=model_used,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                latency_ms=latency_ms,
                status="ok",
            )
        )
        await WorkspaceRepository(self.db).record_activity(
            workspace_id=workspace_id,
            actor_id=actor.id,
            action="generation.completed",
            summary=f"Generated {payload.material_type}: '{material_title}'.",
            details={"material_type": payload.material_type, "context_version": ctx.version},
        )
        await self.db.commit()
        await self.db.refresh(material)
        return LearningMaterialResponse.model_validate(material)

    async def list_materials(
        self,
        *,
        workspace_id: uuid.UUID,
        material_type: str | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> PaginatedResponse[LearningMaterialResponse]:
        filters = [
            LearningMaterial.workspace_id == workspace_id,
            LearningMaterial.deleted_at.is_(None),
        ]
        if material_type:
            filters.append(LearningMaterial.material_type == material_type)
        if search:
            pat = f"%{search.strip()}%"
            filters.append(
                or_(
                    LearningMaterial.title.ilike(pat),
                    LearningMaterial.content_markdown.ilike(pat),
                )
            )

        total = int(
            (
                await self.db.execute(select(func.count(LearningMaterial.id)).where(*filters))
            ).scalar()
            or 0
        )
        stmt = (
            select(LearningMaterial)
            .where(*filters)
            .order_by(LearningMaterial.updated_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = list((await self.db.execute(stmt)).scalars().all())
        return PaginatedResponse(
            items=[LearningMaterialResponse.model_validate(m) for m in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    async def _get_material(
        self,
        *,
        workspace_id: uuid.UUID,
        material_id: uuid.UUID,
    ) -> LearningMaterial:
        mat = (
            await self.db.execute(
                select(LearningMaterial).where(
                    LearningMaterial.id == material_id,
                    LearningMaterial.workspace_id == workspace_id,
                    LearningMaterial.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if mat is None:
            raise AppError(
                code="MATERIAL_NOT_FOUND",
                message="Learning material not found in this workspace.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        return mat

    async def get_material(
        self,
        *,
        workspace_id: uuid.UUID,
        material_id: uuid.UUID,
    ) -> LearningMaterialResponse:
        mat = await self._get_material(workspace_id=workspace_id, material_id=material_id)
        return LearningMaterialResponse.model_validate(mat)

    async def update_material(
        self,
        *,
        workspace_id: uuid.UUID,
        material_id: uuid.UUID,
        payload: LearningMaterialUpdateRequest,
    ) -> LearningMaterialResponse:
        mat = await self._get_material(workspace_id=workspace_id, material_id=material_id)
        data = payload.model_dump(exclude_unset=True)
        for field, value in data.items():
            if field == "title" and value is not None:
                value = value.strip()
            setattr(mat, field, value)
        await self.db.commit()
        await self.db.refresh(mat)
        return LearningMaterialResponse.model_validate(mat)

    async def delete_material(
        self,
        *,
        workspace_id: uuid.UUID,
        material_id: uuid.UUID,
    ) -> None:
        mat = await self._get_material(workspace_id=workspace_id, material_id=material_id)
        mat.deleted_at = datetime.now(UTC)
        await self.db.commit()

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.modules.adaptive.models import ConceptMastery
from app.modules.administration.models import AuditLog, EvaluationRun
from app.modules.administration.schemas import (
    AdminWorkspaceOverviewResponse,
    AuditLogResponse,
    BackgroundJobSummary,
    EvaluationRunCreateRequest,
    EvaluationRunResponse,
    ProviderConfigSummary,
)
from app.modules.documents.models import BackgroundJob, Document
from app.modules.generation.models import AIUsageLog
from app.modules.knowledge.models import Concept, DocumentChunk
from app.modules.tutor.models import Conversation, Message


async def record_audit_log(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID | None,
    actor_user_id: uuid.UUID | None,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        metadata_json=metadata or {},
        ip_address=ip_address,
    )
    db.add(entry)
    return entry


class AdministrationService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_workspace_overview(
        self,
        *,
        workspace_id: uuid.UUID,
    ) -> AdminWorkspaceOverviewResponse:
        settings = get_settings()

        usage_agg = (
            await self.db.execute(
                select(
                    func.count(AIUsageLog.id),
                    func.coalesce(func.sum(AIUsageLog.prompt_tokens), 0),
                    func.coalesce(func.sum(AIUsageLog.completion_tokens), 0),
                ).where(AIUsageLog.workspace_id == workspace_id)
            )
        ).one()

        jobs = list(
            (
                await self.db.execute(
                    select(BackgroundJob)
                    .where(BackgroundJob.workspace_id == workspace_id)
                    .order_by(BackgroundJob.created_at.desc())
                    .limit(15)
                )
            )
            .scalars()
            .all()
        )

        evals = list(
            (
                await self.db.execute(
                    select(EvaluationRun)
                    .where(EvaluationRun.workspace_id == workspace_id)
                    .order_by(EvaluationRun.created_at.desc())
                    .limit(10)
                )
            )
            .scalars()
            .all()
        )

        audits = list(
            (
                await self.db.execute(
                    select(AuditLog)
                    .where(AuditLog.workspace_id == workspace_id)
                    .order_by(AuditLog.created_at.desc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )

        total_prompt = int(usage_agg[1] or 0)
        total_completion = int(usage_agg[2] or 0)
        est_cost = (
            0.0
            if settings.AI_LLM_PROVIDER == "local_grounded"
            else round((total_prompt * 0.15 + total_completion * 0.6) / 1_000_000.0, 6)
        )

        return AdminWorkspaceOverviewResponse(
            providers=ProviderConfigSummary(
                llm_provider=settings.AI_LLM_PROVIDER,
                llm_model=settings.AI_LLM_MODEL,
                embedding_provider=settings.AI_EMBEDDING_PROVIDER,
                embedding_model=settings.AI_EMBEDDING_MODEL,
                stt_provider=settings.AI_STT_PROVIDER,
                tts_provider=settings.AI_TTS_PROVIDER,
                storage_provider=settings.STORAGE_PROVIDER,
                sandbox_provider=settings.SANDBOX_PROVIDER,
                openai_configured=bool(settings.OPENAI_API_KEY),
                gemini_configured=bool(settings.GEMINI_API_KEY),
                anthropic_configured=bool(settings.ANTHROPIC_API_KEY),
            ),
            total_ai_calls=int(usage_agg[0] or 0),
            total_prompt_tokens=total_prompt,
            total_completion_tokens=total_completion,
            estimated_cost_usd=est_cost,
            background_jobs=[
                BackgroundJobSummary(
                    id=j.id,
                    job_type=j.job_type,
                    status=j.status,
                    attempts=j.attempts,
                    error_message=j.error_message,
                    created_at=j.created_at,
                )
                for j in jobs
            ],
            recent_evaluations=[
                EvaluationRunResponse(
                    id=e.id,
                    workspace_id=e.workspace_id,
                    triggered_by=e.triggered_by,
                    eval_type=e.eval_type,
                    status=e.status,
                    sample_count=e.sample_count,
                    metrics=dict(e.metrics or {}),
                    notes=e.notes,
                    created_at=e.created_at,
                )
                for e in evals
            ],
            recent_audit_logs=[
                AuditLogResponse(
                    id=a.id,
                    workspace_id=a.workspace_id,
                    actor_user_id=a.actor_user_id,
                    action=a.action,
                    resource_type=a.resource_type,
                    resource_id=a.resource_id,
                    metadata_json=dict(a.metadata_json or {}),
                    ip_address=a.ip_address,
                    created_at=a.created_at,
                )
                for a in audits
            ],
        )

    async def run_evaluation(
        self,
        *,
        workspace_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        payload: EvaluationRunCreateRequest,
    ) -> EvaluationRunResponse:
        """Compute real deterministic quality metrics over actual workspace records."""
        if payload.eval_type == "rag_groundedness":
            total_docs = int(
                (
                    await self.db.execute(
                        select(func.count(Document.id)).where(
                            Document.workspace_id == workspace_id,
                            Document.status == "completed",
                            Document.deleted_at.is_(None),
                        )
                    )
                ).scalar()
                or 0
            )
            total_chunks = int(
                (
                    await self.db.execute(
                        select(func.count(DocumentChunk.id)).where(
                            DocumentChunk.workspace_id == workspace_id
                        )
                    )
                ).scalar()
                or 0
            )
            embedded_chunks = int(
                (
                    await self.db.execute(
                        select(func.count(DocumentChunk.id)).where(
                            DocumentChunk.workspace_id == workspace_id,
                            DocumentChunk.embedding.is_not(None),
                        )
                    )
                ).scalar()
                or 0
            )
            embedding_coverage = (
                round((embedded_chunks / total_chunks) * 100.0, 1) if total_chunks > 0 else 0.0
            )
            sample_count = total_chunks
            verdict = "healthy" if embedding_coverage >= 95.0 and total_chunks > 0 else "needs_data"
            metrics: dict[str, Any] = {
                "completed_documents": total_docs,
                "total_chunks": total_chunks,
                "embedded_chunks": embedded_chunks,
                "embedding_coverage_pct": embedding_coverage,
                "verdict": verdict,
            }
        elif payload.eval_type == "tutor_citation_rate":
            assistant_msgs = list(
                (
                    await self.db.execute(
                        select(Message)
                        .join(Conversation, Conversation.id == Message.conversation_id)
                        .where(
                            Conversation.workspace_id == workspace_id,
                            Message.role == "assistant",
                        )
                    )
                )
                .scalars()
                .all()
            )
            sample_count = len(assistant_msgs)
            cited_count = sum(1 for m in assistant_msgs if m.citations)
            citation_rate = (
                round((cited_count / sample_count) * 100.0, 1) if sample_count > 0 else 0.0
            )
            citation_verdict = (
                "grounded"
                if citation_rate >= 70.0 and sample_count > 0
                else "insufficient_samples"
            )
            metrics = {
                "assistant_messages": sample_count,
                "messages_with_citations": cited_count,
                "citation_rate_pct": citation_rate,
                "verdict": citation_verdict,
            }
        else:
            total_concepts = int(
                (
                    await self.db.execute(
                        select(func.count(Concept.id)).where(Concept.workspace_id == workspace_id)
                    )
                ).scalar()
                or 0
            )
            mastery_rows = list(
                (
                    await self.db.execute(
                        select(ConceptMastery).where(ConceptMastery.workspace_id == workspace_id)
                    )
                )
                .scalars()
                .all()
            )
            assessed = len(mastery_rows)
            avg_score = (
                round(sum(m.mastery_score for m in mastery_rows) / assessed, 1)
                if assessed > 0
                else 0.0
            )
            coverage = round((assessed / total_concepts) * 100.0, 1) if total_concepts > 0 else 0.0
            sample_count = total_concepts
            metrics = {
                "total_concepts": total_concepts,
                "assessed_concepts": assessed,
                "mastery_coverage_pct": coverage,
                "average_mastery_pct": avg_score,
                "verdict": "active" if assessed > 0 else "no_assessments_yet",
            }

        run = EvaluationRun(
            workspace_id=workspace_id,
            triggered_by=actor_user_id,
            eval_type=payload.eval_type,
            status="completed",
            sample_count=sample_count,
            metrics=metrics,
            notes=payload.notes,
        )
        self.db.add(run)
        await self.db.flush()

        await record_audit_log(
            self.db,
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            action=f"evaluation.run.{payload.eval_type}",
            resource_type="evaluation_run",
            resource_id=str(run.id),
            metadata={"sample_count": sample_count, "metrics": metrics},
        )

        await self.db.commit()
        await self.db.refresh(run)
        return EvaluationRunResponse(
            id=run.id,
            workspace_id=run.workspace_id,
            triggered_by=run.triggered_by,
            eval_type=run.eval_type,
            status=run.status,
            sample_count=run.sample_count,
            metrics=dict(run.metrics or {}),
            notes=run.notes,
            created_at=run.created_at,
        )

    async def list_audit_logs(
        self,
        *,
        workspace_id: uuid.UUID,
        limit: int = 50,
    ) -> list[AuditLogResponse]:
        rows = list(
            (
                await self.db.execute(
                    select(AuditLog)
                    .where(AuditLog.workspace_id == workspace_id)
                    .order_by(AuditLog.created_at.desc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        return [
            AuditLogResponse(
                id=a.id,
                workspace_id=a.workspace_id,
                actor_user_id=a.actor_user_id,
                action=a.action,
                resource_type=a.resource_type,
                resource_id=a.resource_id,
                metadata_json=dict(a.metadata_json or {}),
                ip_address=a.ip_address,
                created_at=a.created_at,
            )
            for a in rows
        ]

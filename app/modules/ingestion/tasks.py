import asyncio
import uuid

from app.core.database import close_database
from app.modules.ingestion.pipeline import run_document_ingestion
from app.workers.celery_app import celery_app


@celery_app.task(
    name="ingestion.process_document",
    bind=True,
    max_retries=2,
    default_retry_delay=15,
)
def process_document_task(self, document_id: str, job_id: str | None = None) -> bool:
    """Celery worker entry point for asynchronous document ingestion."""
    _ = self
    doc_uuid = uuid.UUID(document_id)
    job_uuid = uuid.UUID(job_id) if job_id else None

    async def _run() -> bool:
        try:
            return await run_document_ingestion(document_id=doc_uuid, job_id=job_uuid)
        finally:
            await close_database()

    return asyncio.run(_run())

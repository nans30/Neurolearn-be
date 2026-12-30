import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.integrations.storage.factory import get_storage_provider
from app.modules.documents.models import BackgroundJob, Document, DocumentVersion
from app.modules.ingestion.parsers import extract_document_content
from app.modules.knowledge.service import KnowledgeService
from app.modules.workspaces.repository import WorkspaceRepository

logger = logging.getLogger(__name__)


async def run_document_ingestion(
    *,
    document_id: uuid.UUID,
    job_id: uuid.UUID | None = None,
    db: AsyncSession | None = None,
) -> bool:
    """Execute the idempotent ingestion pipeline for a single document.

    Steps:
    1. Load document & job, skip safely if already completed for the current version.
    2. Mark processing (15%), fetch raw bytes from object storage.
    3. Extract & normalize text/sections (60%).
    4. Upsert DocumentVersion for current_version & update Document metadata (100%).
    5. Record workspace activity and mark BackgroundJob completed (or failed with details).
    """
    owns_session = db is None
    session_factory = get_session_factory() if owns_session else None
    session = db if db is not None else session_factory()  # type: ignore[misc]

    try:
        doc = (
            await session.execute(
                select(Document).where(Document.id == document_id, Document.deleted_at.is_(None))
            )
        ).scalar_one_or_none()
        if doc is None:
            logger.warning("Ingestion skipped: document %s not found.", document_id)
            return False

        job: BackgroundJob | None = None
        if job_id is not None:
            job = (
                await session.execute(select(BackgroundJob).where(BackgroundJob.id == job_id))
            ).scalar_one_or_none()

        # Idempotency guard: do not re-process a completed version
        existing_version = (
            await session.execute(
                select(DocumentVersion).where(
                    DocumentVersion.document_id == doc.id,
                    DocumentVersion.version_number == doc.current_version,
                )
            )
        ).scalar_one_or_none()
        if doc.status == "completed" and existing_version is not None:
            if job is not None and job.status != "completed":
                job.status = "completed"
                job.progress_percent = 100
                job.finished_at = datetime.now(UTC)
                await session.commit()
            return True

        now = datetime.now(UTC)
        doc.status = "processing"
        doc.progress_percent = 15
        doc.error_message = None
        if job is not None:
            job.status = "processing"
            job.progress_percent = 15
            job.attempts += 1
            job.started_at = job.started_at or now
            job.error_message = None
        await session.commit()

        # Fetch original bytes from storage if applicable
        raw_bytes: bytes | None = None
        if doc.storage_key:
            storage = get_storage_provider()
            raw_bytes = storage.get_object(doc.storage_key)

        doc.progress_percent = 50
        if job is not None:
            job.progress_percent = 50
        await session.commit()

        result = extract_document_content(
            source_type=doc.source_type,
            extension=doc.file_extension,
            data=raw_bytes,
            source_url=doc.source_url,
        )

        sections_payload = [sec.to_dict() for sec in result.sections]
        if existing_version is None:
            active_version = DocumentVersion(
                document_id=doc.id,
                workspace_id=doc.workspace_id,
                version_number=doc.current_version,
                content_sha256=doc.content_sha256,
                storage_key=doc.storage_key,
                extracted_text=result.full_text,
                extracted_sections=sections_payload,
                word_count=result.word_count,
                char_count=result.char_count,
            )
            session.add(active_version)
        else:
            existing_version.extracted_text = result.full_text
            existing_version.extracted_sections = sections_payload
            existing_version.word_count = result.word_count
            existing_version.char_count = result.char_count
            active_version = existing_version

        await session.flush()

        doc.progress_percent = 75
        if job is not None:
            job.progress_percent = 75
        await session.commit()

        chunks_created, concepts_extracted = await KnowledgeService(session).index_document_version(
            document=doc,
            version=active_version,
        )

        doc.status = "completed"
        doc.progress_percent = 100
        doc.error_message = None
        doc.page_count = result.page_count
        doc.word_count = result.word_count
        merged_meta = {**(doc.doc_metadata or {}), **result.metadata}
        merged_meta["chunks_indexed"] = chunks_created
        merged_meta["concepts_extracted"] = concepts_extracted
        doc.doc_metadata = merged_meta

        if job is not None:
            job.status = "completed"
            job.progress_percent = 100
            job.finished_at = datetime.now(UTC)

        await WorkspaceRepository(session).record_activity(
            workspace_id=doc.workspace_id,
            actor_id=doc.uploaded_by,
            action="document.processed",
            summary=(
                f"Processed '{doc.title}' ({result.word_count} words, "
                f"{chunks_created} chunks indexed)."
            ),
            details={
                "document_id": str(doc.id),
                "word_count": result.word_count,
                "page_count": result.page_count,
                "chunks_indexed": chunks_created,
                "concepts_extracted": concepts_extracted,
            },
        )
        await session.commit()
        return True
    except Exception as exc:
        logger.exception("Document ingestion failed for document_id=%s", document_id)
        await session.rollback()

        doc = (
            await session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one_or_none()
        if doc is not None:
            doc.status = "failed"
            doc.error_message = str(exc)[:1000]
        if job_id is not None:
            job = (
                await session.execute(select(BackgroundJob).where(BackgroundJob.id == job_id))
            ).scalar_one_or_none()
            if job is not None:
                job.status = "failed"
                job.error_message = str(exc)[:1000]
                job.finished_at = datetime.now(UTC)
        await session.commit()
        return False
    finally:
        if owns_session:
            await session.close()

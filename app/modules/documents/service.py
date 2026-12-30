import hashlib
import logging
import uuid
from pathlib import Path

from fastapi import BackgroundTasks, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.integrations.storage.factory import get_storage_provider
from app.modules.documents.models import BackgroundJob, Document
from app.modules.documents.repository import DocumentRepository
from app.modules.documents.schemas import (
    BackgroundJobResponse,
    BatchUploadResponse,
    DocumentDetailResponse,
    DocumentResponse,
    DocumentVersionSummary,
    ManualTextIngestRequest,
    UrlIngestRequest,
)
from app.modules.ingestion.pipeline import run_document_ingestion
from app.modules.ingestion.tasks import process_document_task
from app.modules.ingestion.validators import validate_uploaded_file, validate_youtube_url
from app.modules.knowledge.service import KnowledgeService
from app.modules.users.models import User
from app.modules.workspaces.models import Workspace
from app.modules.workspaces.repository import WorkspaceRepository
from app.shared.schemas import PaginatedResponse

logger = logging.getLogger(__name__)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DocumentService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = DocumentRepository(db)
        self.ws_repo = WorkspaceRepository(db)
        self.settings = get_settings()

    def _dispatch_ingestion(
        self,
        *,
        document_id: uuid.UUID,
        job: BackgroundJob,
        background_tasks: BackgroundTasks | None,
    ) -> None:
        if self.settings.INGESTION_EXECUTION_MODE == "background" and background_tasks is not None:
            background_tasks.add_task(
                run_document_ingestion,
                document_id=document_id,
                job_id=job.id,
            )
            return

        if self.settings.CELERY_TASK_ALWAYS_EAGER and background_tasks is not None:
            # In eager mode (e.g. automated tests), defer execution cleanly via FastAPI background
            # task so we never nest asyncio.run() inside a running event loop.
            background_tasks.add_task(
                run_document_ingestion,
                document_id=document_id,
                job_id=job.id,
            )
            return

        async_result = process_document_task.delay(str(document_id), str(job.id))
        job.celery_task_id = str(async_result.id)

    async def upload_files(
        self,
        *,
        workspace: Workspace,
        actor: User,
        files: list[UploadFile],
        background_tasks: BackgroundTasks | None = None,
    ) -> BatchUploadResponse:
        if not files:
            raise AppError(
                code="NO_FILES_PROVIDED",
                message="Please select at least one file to upload.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        if len(files) > 10:
            raise AppError(
                code="TOO_MANY_FILES",
                message="You can upload up to 10 files per batch.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        storage = get_storage_provider()
        created_docs: list[Document] = []
        created_pairs: list[tuple[Document, BackgroundJob]] = []
        skipped_duplicates: list[str] = []

        for upload in files:
            data = await upload.read()
            validated = validate_uploaded_file(
                filename=upload.filename,
                content_type=upload.content_type,
                data=data,
                max_size_mb=self.settings.MAX_UPLOAD_SIZE_MB,
            )
            digest = _sha256_bytes(data)

            existing = await self.repo.find_duplicate_in_workspace(
                workspace_id=workspace.id,
                content_sha256=digest,
            )
            if existing is not None:
                skipped_duplicates.append(validated.filename)
                continue

            doc_id = uuid.uuid4()
            storage_key = f"workspaces/{workspace.id}/documents/{doc_id}/v1/{validated.filename}"
            storage.put_object(storage_key, data, content_type=validated.mime_type)

            doc = Document(
                id=doc_id,
                workspace_id=workspace.id,
                uploaded_by=actor.id,
                title=Path(validated.filename).stem[:255] or validated.filename,
                original_filename=validated.filename,
                source_type="file",
                mime_type=validated.mime_type,
                file_extension=validated.extension,
                file_size_bytes=validated.size_bytes,
                content_sha256=digest,
                storage_key=storage_key,
                status="queued",
                progress_percent=5,
                current_version=1,
                doc_metadata={},
            )
            await self.repo.create_document(doc)

            job = BackgroundJob(
                workspace_id=workspace.id,
                document_id=doc.id,
                job_type="document_ingestion",
                status="queued",
                progress_percent=5,
            )
            await self.repo.create_job(job)

            await self.ws_repo.record_activity(
                workspace_id=workspace.id,
                actor_id=actor.id,
                action="document.uploaded",
                summary=f"Uploaded '{validated.filename}' for ingestion.",
                details={"document_id": str(doc.id), "extension": validated.extension},
            )
            created_docs.append(doc)
            created_pairs.append((doc, job))

        await self.db.commit()

        for doc, job in created_pairs:
            self._dispatch_ingestion(
                document_id=doc.id,
                job=job,
                background_tasks=background_tasks,
            )
        if any(job.celery_task_id for _, job in created_pairs):
            await self.db.commit()

        for doc in created_docs:
            await self.db.refresh(doc)

        return BatchUploadResponse(
            documents=[DocumentResponse.model_validate(d) for d in created_docs],
            skipped_duplicates=skipped_duplicates,
        )

    async def ingest_manual_text(
        self,
        *,
        workspace: Workspace,
        actor: User,
        payload: ManualTextIngestRequest,
        background_tasks: BackgroundTasks | None = None,
    ) -> DocumentResponse:
        raw_bytes = payload.content.encode("utf-8")
        digest = _sha256_bytes(raw_bytes)

        existing = await self.repo.find_duplicate_in_workspace(
            workspace_id=workspace.id,
            content_sha256=digest,
        )
        if existing is not None:
            raise AppError(
                code="DUPLICATE_DOCUMENT",
                message="Identical text content already exists in this workspace.",
                status_code=status.HTTP_409_CONFLICT,
                details={"existing_document_id": str(existing.id)},
            )

        doc_id = uuid.uuid4()
        storage_key = f"workspaces/{workspace.id}/documents/{doc_id}/v1/manual.txt"
        get_storage_provider().put_object(storage_key, raw_bytes, content_type="text/plain")

        doc = Document(
            id=doc_id,
            workspace_id=workspace.id,
            uploaded_by=actor.id,
            title=payload.title.strip(),
            original_filename=f"{payload.title.strip()[:80]}.txt",
            source_type="manual_text",
            mime_type="text/plain",
            file_extension="txt",
            file_size_bytes=len(raw_bytes),
            content_sha256=digest,
            storage_key=storage_key,
            status="queued",
            progress_percent=5,
            current_version=1,
            doc_metadata={},
        )
        await self.repo.create_document(doc)

        job = BackgroundJob(
            workspace_id=workspace.id,
            document_id=doc.id,
            job_type="document_ingestion",
            status="queued",
            progress_percent=5,
        )
        await self.repo.create_job(job)

        await self.ws_repo.record_activity(
            workspace_id=workspace.id,
            actor_id=actor.id,
            action="document.uploaded",
            summary=f"Added manual text document '{doc.title}'.",
            details={"document_id": str(doc.id), "source_type": "manual_text"},
        )
        await self.db.commit()

        self._dispatch_ingestion(
            document_id=doc.id,
            job=job,
            background_tasks=background_tasks,
        )
        if job.celery_task_id:
            await self.db.commit()

        await self.db.refresh(doc)
        return DocumentResponse.model_validate(doc)

    async def ingest_youtube_url(
        self,
        *,
        workspace: Workspace,
        actor: User,
        payload: UrlIngestRequest,
        background_tasks: BackgroundTasks | None = None,
    ) -> DocumentResponse:
        url = validate_youtube_url(payload.url)
        digest = _sha256_bytes(url.encode("utf-8"))

        existing = await self.repo.find_duplicate_in_workspace(
            workspace_id=workspace.id,
            content_sha256=digest,
        )
        if existing is not None:
            raise AppError(
                code="DUPLICATE_DOCUMENT",
                message="This YouTube URL has already been added to this workspace.",
                status_code=status.HTTP_409_CONFLICT,
                details={"existing_document_id": str(existing.id)},
            )

        doc = Document(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            uploaded_by=actor.id,
            title=(payload.title.strip() if payload.title else url[:120]),
            source_type="youtube_url",
            mime_type="text/uri-list",
            file_extension=None,
            file_size_bytes=0,
            content_sha256=digest,
            storage_key=None,
            source_url=url,
            status="queued",
            progress_percent=5,
            current_version=1,
            doc_metadata={"url": url},
        )
        await self.repo.create_document(doc)

        job = BackgroundJob(
            workspace_id=workspace.id,
            document_id=doc.id,
            job_type="document_ingestion",
            status="queued",
            progress_percent=5,
        )
        await self.repo.create_job(job)

        await self.ws_repo.record_activity(
            workspace_id=workspace.id,
            actor_id=actor.id,
            action="document.uploaded",
            summary=f"Added YouTube URL '{doc.title}'.",
            details={"document_id": str(doc.id), "source_type": "youtube_url"},
        )
        await self.db.commit()

        self._dispatch_ingestion(
            document_id=doc.id,
            job=job,
            background_tasks=background_tasks,
        )
        if job.celery_task_id:
            await self.db.commit()

        await self.db.refresh(doc)
        return DocumentResponse.model_validate(doc)

    async def list_documents(
        self,
        *,
        workspace: Workspace,
        status_filter: str | None = None,
        source_type: str | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> PaginatedResponse[DocumentResponse]:
        rows, total = await self.repo.list_in_workspace(
            workspace_id=workspace.id,
            status_filter=status_filter,
            source_type=source_type,
            search=search,
            page=page,
            page_size=page_size,
        )
        return PaginatedResponse(
            items=[DocumentResponse.model_validate(d) for d in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    async def get_document_detail(
        self,
        *,
        workspace: Workspace,
        document_id: uuid.UUID,
    ) -> DocumentDetailResponse:
        doc = await self.repo.get_in_workspace(
            workspace_id=workspace.id,
            document_id=document_id,
            with_relations=True,
        )
        if doc is None:
            raise AppError(
                code="DOCUMENT_NOT_FOUND",
                message="Document not found in this workspace.",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        latest = doc.versions[0] if doc.versions else None
        preview = None
        sections_count = 0
        if latest is not None:
            if latest.extracted_text:
                preview = latest.extracted_text[:4000]
            sections_count = len(latest.extracted_sections or [])

        base = DocumentResponse.model_validate(doc).model_dump()
        return DocumentDetailResponse(
            **base,
            extracted_text_preview=preview,
            sections_count=sections_count,
            latest_version=DocumentVersionSummary.model_validate(latest) if latest else None,
            recent_jobs=[BackgroundJobResponse.model_validate(j) for j in doc.jobs[:5]],
        )

    async def retry_document(
        self,
        *,
        workspace: Workspace,
        actor: User,
        document_id: uuid.UUID,
        background_tasks: BackgroundTasks | None = None,
    ) -> DocumentResponse:
        doc = await self.repo.get_in_workspace(
            workspace_id=workspace.id,
            document_id=document_id,
        )
        if doc is None:
            raise AppError(
                code="DOCUMENT_NOT_FOUND",
                message="Document not found in this workspace.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if doc.status not in {"failed", "uploaded"}:
            raise AppError(
                code="RETRY_NOT_ALLOWED",
                message=f"Cannot retry a document in '{doc.status}' state.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        doc.status = "queued"
        doc.progress_percent = 5
        doc.error_message = None

        job = BackgroundJob(
            workspace_id=workspace.id,
            document_id=doc.id,
            job_type="document_ingestion",
            status="queued",
            progress_percent=5,
        )
        await self.repo.create_job(job)

        await self.ws_repo.record_activity(
            workspace_id=workspace.id,
            actor_id=actor.id,
            action="document.retried",
            summary=f"Retried ingestion for '{doc.title}'.",
            details={"document_id": str(doc.id)},
        )
        await self.db.commit()

        self._dispatch_ingestion(
            document_id=doc.id,
            job=job,
            background_tasks=background_tasks,
        )
        if job.celery_task_id:
            await self.db.commit()

        await self.db.refresh(doc)
        return DocumentResponse.model_validate(doc)

    async def delete_document(
        self,
        *,
        workspace: Workspace,
        actor: User,
        document_id: uuid.UUID,
    ) -> None:
        doc = await self.repo.get_in_workspace(
            workspace_id=workspace.id,
            document_id=document_id,
        )
        if doc is None:
            raise AppError(
                code="DOCUMENT_NOT_FOUND",
                message="Document not found in this workspace.",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        storage_key = doc.storage_key
        title = doc.title
        await self.repo.hard_delete(doc)
        await self.db.flush()
        await KnowledgeService(self.db).sync_context_counts(workspace.id, bump_version=True)
        await self.ws_repo.record_activity(
            workspace_id=workspace.id,
            actor_id=actor.id,
            action="document.deleted",
            summary=f"Deleted document '{title}'.",
            details={"document_id": str(document_id)},
        )
        await self.db.commit()

        if storage_key:
            try:
                get_storage_provider().delete_object(storage_key)
            except Exception:
                logger.warning("Failed to delete storage object %s", storage_key)

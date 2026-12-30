import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.documents.models import BackgroundJob, Document, DocumentVersion


class DocumentRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def find_duplicate_in_workspace(
        self,
        *,
        workspace_id: uuid.UUID,
        content_sha256: str,
    ) -> Document | None:
        stmt = select(Document).where(
            Document.workspace_id == workspace_id,
            Document.content_sha256 == content_sha256,
            Document.deleted_at.is_(None),
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def create_document(self, document: Document) -> Document:
        self.db.add(document)
        await self.db.flush()
        return document

    async def create_job(self, job: BackgroundJob) -> BackgroundJob:
        self.db.add(job)
        await self.db.flush()
        return job

    async def get_in_workspace(
        self,
        *,
        workspace_id: uuid.UUID,
        document_id: uuid.UUID,
        with_relations: bool = False,
    ) -> Document | None:
        stmt = select(Document).where(
            Document.id == document_id,
            Document.workspace_id == workspace_id,
            Document.deleted_at.is_(None),
        )
        if with_relations:
            stmt = stmt.options(
                selectinload(Document.versions),
                selectinload(Document.jobs),
            )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def list_in_workspace(
        self,
        *,
        workspace_id: uuid.UUID,
        status_filter: str | None = None,
        source_type: str | None = None,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Document], int]:
        filters = [
            Document.workspace_id == workspace_id,
            Document.deleted_at.is_(None),
        ]
        if status_filter:
            filters.append(Document.status == status_filter)
        if source_type:
            filters.append(Document.source_type == source_type)
        if search:
            pattern = f"%{search.strip()}%"
            filters.append(
                or_(
                    Document.title.ilike(pattern),
                    Document.original_filename.ilike(pattern),
                )
            )

        total = int(
            (await self.db.execute(select(func.count(Document.id)).where(*filters))).scalar() or 0
        )

        stmt = (
            select(Document)
            .where(*filters)
            .order_by(Document.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = list((await self.db.execute(stmt)).scalars().all())
        return rows, total

    async def get_latest_version(self, document_id: uuid.UUID) -> DocumentVersion | None:
        stmt = (
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document_id)
            .order_by(DocumentVersion.version_number.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def hard_delete(self, document: Document) -> None:
        await self.db.delete(document)

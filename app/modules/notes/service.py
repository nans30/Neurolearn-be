import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import NotFoundError
from app.modules.notes.models import Note, NoteTag
from app.modules.notes.schemas import NoteCreateRequest, NoteResponse, NoteUpdateRequest


def _normalize_tags(tags: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in tags:
        tag = raw.strip().lower()[:64]
        if tag and tag not in seen:
            seen.add(tag)
            cleaned.append(tag)
    return cleaned


def _to_response(note: Note) -> NoteResponse:
    return NoteResponse(
        id=note.id,
        workspace_id=note.workspace_id,
        author_id=note.author_id,
        title=note.title,
        content_markdown=note.content_markdown,
        tags=sorted(t.tag for t in note.tags),
        linked_concept_ids=list(note.linked_concept_ids or []),
        is_pinned=note.is_pinned,
        created_at=note.created_at,
        updated_at=note.updated_at,
    )


class NotesService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_notes(
        self,
        *,
        workspace_id: uuid.UUID,
        tag: str | None = None,
        search: str | None = None,
    ) -> list[NoteResponse]:
        stmt = (
            select(Note)
            .options(selectinload(Note.tags))
            .where(Note.workspace_id == workspace_id, Note.deleted_at.is_(None))
            .order_by(Note.is_pinned.desc(), Note.updated_at.desc())
        )
        if tag:
            stmt = stmt.join(NoteTag).where(NoteTag.tag == tag.strip().lower())
        if search:
            like = f"%{search.strip()}%"
            stmt = stmt.where(Note.title.ilike(like) | Note.content_markdown.ilike(like))
        notes = list((await self.db.execute(stmt)).scalars().unique().all())
        return [_to_response(n) for n in notes]

    async def create_note(
        self,
        *,
        workspace_id: uuid.UUID,
        author_id: uuid.UUID,
        payload: NoteCreateRequest,
    ) -> NoteResponse:
        note = Note(
            workspace_id=workspace_id,
            author_id=author_id,
            title=payload.title.strip(),
            content_markdown=payload.content_markdown,
            linked_concept_ids=payload.linked_concept_ids,
            is_pinned=payload.is_pinned,
        )
        self.db.add(note)
        await self.db.flush()

        for tag in _normalize_tags(payload.tags):
            self.db.add(NoteTag(note_id=note.id, tag=tag))

        await self.db.commit()
        refreshed = (
            await self.db.execute(
                select(Note).options(selectinload(Note.tags)).where(Note.id == note.id)
            )
        ).scalar_one()
        return _to_response(refreshed)

    async def get_note_model(self, *, note_id: uuid.UUID) -> Note:
        note = (
            await self.db.execute(
                select(Note)
                .options(selectinload(Note.tags))
                .where(Note.id == note_id, Note.deleted_at.is_(None))
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if note is None:
            raise NotFoundError("Note not found.", code="NOTE_NOT_FOUND")
        return note

    async def update_note(
        self,
        *,
        note: Note,
        payload: NoteUpdateRequest,
    ) -> NoteResponse:
        if payload.title is not None:
            note.title = payload.title.strip()
        if payload.content_markdown is not None:
            note.content_markdown = payload.content_markdown
        if payload.linked_concept_ids is not None:
            note.linked_concept_ids = payload.linked_concept_ids
        if payload.is_pinned is not None:
            note.is_pinned = payload.is_pinned
        if payload.tags is not None:
            await self.db.execute(delete(NoteTag).where(NoteTag.note_id == note.id))
            for tag in _normalize_tags(payload.tags):
                self.db.add(NoteTag(note_id=note.id, tag=tag))

        await self.db.commit()
        refreshed = await self.get_note_model(note_id=note.id)
        return _to_response(refreshed)

    async def delete_note(self, *, note: Note) -> None:
        note.deleted_at = datetime.now(UTC)
        await self.db.commit()

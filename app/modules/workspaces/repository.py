import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.models import User
from app.modules.workspaces.models import Workspace, WorkspaceActivity, WorkspaceMember


class WorkspaceRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def slug_exists_for_owner(self, owner_id: uuid.UUID, slug: str) -> bool:
        stmt = select(func.count(Workspace.id)).where(
            Workspace.owner_id == owner_id,
            Workspace.slug == slug,
        )
        result = await self.db.execute(stmt)
        return (result.scalar() or 0) > 0

    async def create_workspace(
        self,
        *,
        owner_id: uuid.UUID,
        name: str,
        slug: str,
        description: str | None,
        category: str,
        color: str,
        settings: dict[str, Any],
    ) -> Workspace:
        workspace = Workspace(
            owner_id=owner_id,
            name=name,
            slug=slug,
            description=description,
            category=category,
            color=color,
            settings=settings,
        )
        member = WorkspaceMember(
            workspace=workspace,
            user_id=owner_id,
            role="owner",
        )
        self.db.add(workspace)
        self.db.add(member)
        await self.db.flush()
        return workspace

    async def get_workspace_and_membership(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> tuple[Workspace, WorkspaceMember] | None:
        stmt = (
            select(Workspace, WorkspaceMember)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(
                Workspace.id == workspace_id,
                Workspace.deleted_at.is_(None),
                WorkspaceMember.user_id == user_id,
            )
        )
        result = await self.db.execute(stmt)
        row = result.first()
        if row is None:
            return None
        return row[0], row[1]

    async def list_for_user(
        self,
        *,
        user_id: uuid.UUID,
        category: str | None = None,
        search: str | None = None,
        include_archived: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[tuple[Workspace, str, int]], int]:
        member_count_subq = (
            select(
                WorkspaceMember.workspace_id,
                func.count(WorkspaceMember.id).label("member_count"),
            )
            .group_by(WorkspaceMember.workspace_id)
            .subquery()
        )

        filters = [
            Workspace.deleted_at.is_(None),
            WorkspaceMember.user_id == user_id,
        ]
        if not include_archived:
            filters.append(Workspace.is_archived.is_(False))
        if category:
            filters.append(Workspace.category == category)
        if search:
            pattern = f"%{search.strip()}%"
            filters.append(
                or_(
                    Workspace.name.ilike(pattern),
                    Workspace.description.ilike(pattern),
                )
            )

        count_stmt = (
            select(func.count(Workspace.id))
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(*filters)
        )
        total = int((await self.db.execute(count_stmt)).scalar() or 0)

        stmt = (
            select(
                Workspace,
                WorkspaceMember.role,
                func.coalesce(member_count_subq.c.member_count, 1),
            )
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .outerjoin(
                member_count_subq,
                member_count_subq.c.workspace_id == Workspace.id,
            )
            .where(*filters)
            .order_by(Workspace.updated_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await self.db.execute(stmt)).all()
        return [(row[0], str(row[1]), int(row[2])) for row in rows], total

    async def count_members(self, workspace_id: uuid.UUID) -> int:
        stmt = select(func.count(WorkspaceMember.id)).where(
            WorkspaceMember.workspace_id == workspace_id
        )
        return int((await self.db.execute(stmt)).scalar() or 0)

    async def list_members(
        self,
        workspace_id: uuid.UUID,
    ) -> list[tuple[WorkspaceMember, User]]:
        stmt = (
            select(WorkspaceMember, User)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace_id, User.deleted_at.is_(None))
            .order_by(WorkspaceMember.joined_at.asc())
        )
        rows = (await self.db.execute(stmt)).all()
        return [(row[0], row[1]) for row in rows]

    async def get_member(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> WorkspaceMember | None:
        stmt = select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_member(
        self,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
    ) -> WorkspaceMember:
        member = WorkspaceMember(workspace_id=workspace_id, user_id=user_id, role=role)
        self.db.add(member)
        await self.db.flush()
        return member

    async def delete_member(self, member: WorkspaceMember) -> None:
        await self.db.delete(member)

    async def soft_delete_workspace(self, workspace: Workspace) -> None:
        workspace.deleted_at = datetime.now(UTC)

    async def record_activity(
        self,
        *,
        workspace_id: uuid.UUID,
        actor_id: uuid.UUID | None,
        action: str,
        summary: str,
        details: dict[str, Any] | None = None,
    ) -> WorkspaceActivity:
        activity = WorkspaceActivity(
            workspace_id=workspace_id,
            actor_id=actor_id,
            action=action,
            summary=summary,
            details=details or {},
        )
        self.db.add(activity)
        await self.db.flush()
        return activity

    async def list_activities(
        self,
        *,
        workspace_id: uuid.UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[tuple[WorkspaceActivity, str | None]], int]:
        count_stmt = select(func.count(WorkspaceActivity.id)).where(
            WorkspaceActivity.workspace_id == workspace_id
        )
        total = int((await self.db.execute(count_stmt)).scalar() or 0)

        stmt = (
            select(WorkspaceActivity, User.full_name)
            .outerjoin(User, User.id == WorkspaceActivity.actor_id)
            .where(WorkspaceActivity.workspace_id == workspace_id)
            .order_by(WorkspaceActivity.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        rows = (await self.db.execute(stmt)).all()
        return [(row[0], row[1]) for row in rows], total

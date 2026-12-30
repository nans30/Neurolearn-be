import re
import secrets
import uuid

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.modules.workspaces.models import Workspace, WorkspaceMember
from app.modules.workspaces.repository import WorkspaceRepository
from app.modules.workspaces.schemas import (
    WorkspaceActivityResponse,
    WorkspaceCreateRequest,
    WorkspaceMemberAddRequest,
    WorkspaceMemberResponse,
    WorkspaceMemberUpdateRequest,
    WorkspaceResponse,
    WorkspaceRole,
    WorkspaceUpdateRequest,
)
from app.shared.schemas import PaginatedResponse


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return cleaned[:110] or "workspace"


def _to_workspace_response(
    workspace: Workspace,
    role: str,
    member_count: int,
) -> WorkspaceResponse:
    return WorkspaceResponse(
        id=workspace.id,
        owner_id=workspace.owner_id,
        name=workspace.name,
        slug=workspace.slug,
        description=workspace.description,
        category=workspace.category,
        color=workspace.color,
        settings=workspace.settings,
        is_archived=workspace.is_archived,
        current_user_role=role,  # type: ignore[arg-type]
        member_count=member_count,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


class WorkspaceService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = WorkspaceRepository(db)
        self.user_repo = UserRepository(db)

    async def _generate_unique_slug(self, owner_id: uuid.UUID, name: str) -> str:
        base_slug = _slugify(name)
        candidate = base_slug
        while await self.repo.slug_exists_for_owner(owner_id, candidate):
            candidate = f"{base_slug}-{secrets.token_hex(2)}"
        return candidate

    async def create_workspace(
        self,
        user: User,
        payload: WorkspaceCreateRequest,
    ) -> WorkspaceResponse:
        slug = await self._generate_unique_slug(user.id, payload.name)
        workspace = await self.repo.create_workspace(
            owner_id=user.id,
            name=payload.name.strip(),
            slug=slug,
            description=payload.description.strip() if payload.description else None,
            category=payload.category,
            color=payload.color,
            settings=payload.settings,
        )
        await self.repo.record_activity(
            workspace_id=workspace.id,
            actor_id=user.id,
            action="workspace.created",
            summary=f"Created workspace '{workspace.name}'.",
            details={"category": workspace.category},
        )
        await self.db.commit()
        await self.db.refresh(workspace)
        return _to_workspace_response(workspace, "owner", 1)

    async def list_workspaces(
        self,
        user: User,
        *,
        category: str | None = None,
        search: str | None = None,
        include_archived: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> PaginatedResponse[WorkspaceResponse]:
        rows, total = await self.repo.list_for_user(
            user_id=user.id,
            category=category,
            search=search,
            include_archived=include_archived,
            page=page,
            page_size=page_size,
        )
        items = [_to_workspace_response(ws, role, count) for ws, role, count in rows]
        return PaginatedResponse(items=items, total=total, page=page, page_size=page_size)

    async def get_workspace(
        self,
        workspace: Workspace,
        membership: WorkspaceMember,
    ) -> WorkspaceResponse:
        count = await self.repo.count_members(workspace.id)
        return _to_workspace_response(workspace, membership.role, count)

    async def update_workspace(
        self,
        *,
        workspace: Workspace,
        membership: WorkspaceMember,
        actor: User,
        payload: WorkspaceUpdateRequest,
    ) -> WorkspaceResponse:
        data = payload.model_dump(exclude_unset=True)
        changed_fields: list[str] = []

        for field, value in data.items():
            if field == "name" and value is not None:
                value = value.strip()
            if field == "description" and value is not None:
                value = value.strip()
            setattr(workspace, field, value)
            changed_fields.append(field)

        if changed_fields:
            await self.repo.record_activity(
                workspace_id=workspace.id,
                actor_id=actor.id,
                action="workspace.updated",
                summary=f"Updated workspace settings ({', '.join(changed_fields)}).",
                details={"fields": changed_fields},
            )
            await self.db.commit()
            await self.db.refresh(workspace)

        count = await self.repo.count_members(workspace.id)
        return _to_workspace_response(workspace, membership.role, count)

    async def delete_workspace(self, *, workspace: Workspace, actor: User) -> None:
        await self.repo.soft_delete_workspace(workspace)
        await self.repo.record_activity(
            workspace_id=workspace.id,
            actor_id=actor.id,
            action="workspace.deleted",
            summary=f"Deleted workspace '{workspace.name}'.",
        )
        await self.db.commit()

    async def list_members(self, workspace_id: uuid.UUID) -> list[WorkspaceMemberResponse]:
        rows = await self.repo.list_members(workspace_id)
        return [
            WorkspaceMemberResponse(
                id=member.id,
                workspace_id=member.workspace_id,
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
                role=member.role,  # type: ignore[arg-type]
                joined_at=member.joined_at,
            )
            for member, user in rows
        ]

    async def add_member(
        self,
        *,
        workspace: Workspace,
        actor: User,
        payload: WorkspaceMemberAddRequest,
    ) -> WorkspaceMemberResponse:
        target_user = await self.user_repo.get_by_email(payload.email, with_profile=False)
        if target_user is None or not target_user.is_active:
            raise AppError(
                code="USER_NOT_FOUND",
                message="No active user found with that email address.",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        existing = await self.repo.get_member(
            workspace_id=workspace.id,
            user_id=target_user.id,
        )
        if existing is not None:
            raise AppError(
                code="MEMBER_ALREADY_EXISTS",
                message="This user is already a member of the workspace.",
                status_code=status.HTTP_409_CONFLICT,
            )

        member = await self.repo.add_member(
            workspace_id=workspace.id,
            user_id=target_user.id,
            role=payload.role,
        )
        await self.repo.record_activity(
            workspace_id=workspace.id,
            actor_id=actor.id,
            action="workspace.member_added",
            summary=f"Added {target_user.email} as {payload.role}.",
            details={"member_user_id": str(target_user.id), "role": payload.role},
        )
        await self.db.commit()
        await self.db.refresh(member)

        return WorkspaceMemberResponse(
            id=member.id,
            workspace_id=member.workspace_id,
            user_id=target_user.id,
            email=target_user.email,
            full_name=target_user.full_name,
            role=member.role,  # type: ignore[arg-type]
            joined_at=member.joined_at,
        )

    async def update_member_role(
        self,
        *,
        workspace: Workspace,
        actor: User,
        member_user_id: uuid.UUID,
        payload: WorkspaceMemberUpdateRequest,
    ) -> WorkspaceMemberResponse:
        member = await self.repo.get_member(
            workspace_id=workspace.id,
            user_id=member_user_id,
        )
        if member is None:
            raise AppError(
                code="MEMBER_NOT_FOUND",
                message="Workspace member not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if member.role == "owner":
            raise AppError(
                code="CANNOT_MODIFY_OWNER",
                message="Cannot change the role of the workspace owner.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        member.role = payload.role
        target_user = await self.user_repo.get_by_id(member_user_id, with_profile=False)
        await self.repo.record_activity(
            workspace_id=workspace.id,
            actor_id=actor.id,
            action="workspace.member_updated",
            summary=f"Updated member role to {payload.role}.",
            details={"member_user_id": str(member_user_id), "role": payload.role},
        )
        await self.db.commit()
        await self.db.refresh(member)

        return WorkspaceMemberResponse(
            id=member.id,
            workspace_id=member.workspace_id,
            user_id=member.user_id,
            email=target_user.email if target_user else "unknown@example.com",
            full_name=target_user.full_name if target_user else "Unknown",
            role=member.role,  # type: ignore[arg-type]
            joined_at=member.joined_at,
        )

    async def remove_member(
        self,
        *,
        workspace: Workspace,
        actor: User,
        member_user_id: uuid.UUID,
    ) -> None:
        member = await self.repo.get_member(
            workspace_id=workspace.id,
            user_id=member_user_id,
        )
        if member is None:
            raise AppError(
                code="MEMBER_NOT_FOUND",
                message="Workspace member not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if member.role == "owner":
            raise AppError(
                code="CANNOT_REMOVE_OWNER",
                message="The workspace owner cannot be removed.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        await self.repo.delete_member(member)
        await self.repo.record_activity(
            workspace_id=workspace.id,
            actor_id=actor.id,
            action="workspace.member_removed",
            summary="Removed a member from the workspace.",
            details={"member_user_id": str(member_user_id)},
        )
        await self.db.commit()

    async def list_activities(
        self,
        *,
        workspace_id: uuid.UUID,
        page: int = 1,
        page_size: int = 20,
    ) -> PaginatedResponse[WorkspaceActivityResponse]:
        rows, total = await self.repo.list_activities(
            workspace_id=workspace_id,
            page=page,
            page_size=page_size,
        )
        items = [
            WorkspaceActivityResponse(
                id=activity.id,
                workspace_id=activity.workspace_id,
                actor_id=activity.actor_id,
                actor_name=actor_name,
                action=activity.action,
                summary=activity.summary,
                details=activity.details,
                created_at=activity.created_at,
            )
            for activity, actor_name in rows
        ]
        return PaginatedResponse(items=items, total=total, page=page, page_size=page_size)


def assert_workspace_role(
    membership: WorkspaceMember,
    allowed_roles: tuple[WorkspaceRole, ...],
) -> None:
    if membership.role not in allowed_roles:
        raise AppError(
            code="WORKSPACE_FORBIDDEN",
            message="You do not have sufficient permissions in this workspace.",
            status_code=status.HTTP_403_FORBIDDEN,
        )

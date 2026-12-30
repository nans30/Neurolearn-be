import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.users.models import Profile, User


class UserRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_by_id(self, user_id: uuid.UUID, *, with_profile: bool = True) -> User | None:
        stmt = select(User).where(User.id == user_id, User.deleted_at.is_(None))
        if with_profile:
            stmt = stmt.options(selectinload(User.profile))
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str, *, with_profile: bool = True) -> User | None:
        normalized = email.strip().lower()
        stmt = select(User).where(User.email == normalized, User.deleted_at.is_(None))
        if with_profile:
            stmt = stmt.options(selectinload(User.profile))
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def create_user_with_profile(
        self,
        *,
        email: str,
        password_hash: str,
        full_name: str,
        role: str = "user",
    ) -> User:
        user = User(
            email=email.strip().lower(),
            password_hash=password_hash,
            full_name=full_name.strip(),
            role=role,
        )
        profile = Profile(
            user=user,
            display_name=full_name.strip(),
            learning_preferences={},
            settings={},
        )
        self.db.add(user)
        self.db.add(profile)
        await self.db.flush()
        return user

    async def get_or_create_profile(self, user: User) -> Profile:
        stmt = select(Profile).where(Profile.user_id == user.id)
        result = await self.db.execute(stmt)
        profile = result.scalar_one_or_none()
        if profile is None:
            profile = Profile(
                user_id=user.id,
                display_name=user.full_name,
                learning_preferences={},
                settings={},
            )
            self.db.add(profile)
            await self.db.flush()
        return profile

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.modules.users.schemas import ProfileUpdateRequest


class UserService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = UserRepository(db)

    async def get_profile(self, user: User) -> User:
        await self.repo.get_or_create_profile(user)
        loaded = await self.repo.get_by_id(user.id, with_profile=True)
        return loaded or user

    async def update_profile(self, user: User, payload: ProfileUpdateRequest) -> User:
        profile = await self.repo.get_or_create_profile(user)
        data = payload.model_dump(exclude_unset=True)

        if "full_name" in data and data["full_name"] is not None:
            user.full_name = data.pop("full_name").strip()
        else:
            data.pop("full_name", None)

        for field, value in data.items():
            setattr(profile, field, value)

        await self.db.commit()
        loaded = await self.repo.get_by_id(user.id, with_profile=True)
        return loaded or user

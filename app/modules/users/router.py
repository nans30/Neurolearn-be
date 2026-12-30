from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.users.models import User
from app.modules.users.schemas import ProfileUpdateRequest, UserWithProfileResponse
from app.modules.users.service import UserService

router = APIRouter(prefix="/users", tags=["Users"])


@router.get(
    "/me/profile",
    response_model=UserWithProfileResponse,
    summary="Get current user's profile and learning preferences",
)
async def get_my_profile(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserWithProfileResponse:
    user = await UserService(db).get_profile(current_user)
    return UserWithProfileResponse.model_validate(user)


@router.patch(
    "/me/profile",
    response_model=UserWithProfileResponse,
    summary="Update current user's profile, learning preferences, and settings",
)
async def update_my_profile(
    payload: ProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserWithProfileResponse:
    user = await UserService(db).update_profile(current_user, payload)
    return UserWithProfileResponse.model_validate(user)

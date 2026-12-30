import logging
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.security import (
    create_access_token,
    generate_opaque_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.modules.auth.repository import AuthRepository
from app.modules.auth.schemas import (
    AuthResponse,
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
    TokenPairResponse,
)
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.modules.users.schemas import UserWithProfileResponse

logger = logging.getLogger(__name__)


class AuthService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.user_repo = UserRepository(db)
        self.auth_repo = AuthRepository(db)
        self.settings = get_settings()

    async def _issue_token_pair(
        self,
        *,
        user: User,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> TokenPairResponse:
        access_token, expires_in = create_access_token(
            subject=str(user.id),
            role=user.role,
        )
        raw_refresh = generate_opaque_token()
        expires_at = datetime.now(UTC) + timedelta(days=self.settings.REFRESH_TOKEN_EXPIRE_DAYS)

        await self.auth_repo.create_session(
            user_id=user.id,
            refresh_token_hash=hash_token(raw_refresh),
            expires_at=expires_at,
            user_agent=user_agent,
            ip_address=ip_address,
        )

        return TokenPairResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=expires_in,
        )

    async def register(
        self,
        payload: RegisterRequest,
        *,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> AuthResponse:
        existing = await self.user_repo.get_by_email(payload.email, with_profile=False)
        if existing is not None:
            raise AppError(
                code="EMAIL_ALREADY_REGISTERED",
                message="An account with this email already exists.",
                status_code=status.HTTP_409_CONFLICT,
            )

        user = await self.user_repo.create_user_with_profile(
            email=payload.email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name,
        )
        user.last_login_at = datetime.now(UTC)
        tokens = await self._issue_token_pair(
            user=user,
            user_agent=user_agent,
            ip_address=ip_address,
        )
        await self.db.commit()

        loaded = await self.user_repo.get_by_id(user.id, with_profile=True)
        return AuthResponse(
            user=UserWithProfileResponse.model_validate(loaded or user),
            tokens=tokens,
        )

    async def login(
        self,
        payload: LoginRequest,
        *,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> AuthResponse:
        user = await self.user_repo.get_by_email(payload.email, with_profile=True)
        if user is None or not verify_password(payload.password, user.password_hash):
            raise AppError(
                code="INVALID_CREDENTIALS",
                message="Invalid email or password.",
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        if not user.is_active:
            raise AppError(
                code="ACCOUNT_DISABLED",
                message="This account has been deactivated.",
                status_code=status.HTTP_403_FORBIDDEN,
            )

        user.last_login_at = datetime.now(UTC)
        tokens = await self._issue_token_pair(
            user=user,
            user_agent=user_agent,
            ip_address=ip_address,
        )
        await self.db.commit()
        loaded = await self.user_repo.get_by_id(user.id, with_profile=True)
        return AuthResponse(
            user=UserWithProfileResponse.model_validate(loaded or user),
            tokens=tokens,
        )

    async def refresh(
        self,
        payload: RefreshRequest,
        *,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> TokenPairResponse:
        token_hash = hash_token(payload.refresh_token)
        session = await self.auth_repo.get_session_by_token_hash(token_hash)
        now = datetime.now(UTC)

        if session is None or session.revoked_at is not None or session.expires_at <= now:
            raise AppError(
                code="INVALID_REFRESH_TOKEN",
                message="Refresh token is invalid, revoked, or expired.",
                status_code=status.HTTP_401_UNAUTHORIZED,
            )

        user = await self.user_repo.get_by_id(session.user_id, with_profile=False)
        if user is None or not user.is_active:
            raise AppError(
                code="ACCOUNT_UNAVAILABLE",
                message="User account is no longer active.",
                status_code=status.HTTP_401_UNAUTHORIZED,
            )

        # Rotate refresh token: revoke old session and create a fresh one
        session.revoked_at = now
        tokens = await self._issue_token_pair(
            user=user,
            user_agent=user_agent,
            ip_address=ip_address,
        )
        await self.db.commit()
        return tokens

    async def logout(self, payload: LogoutRequest) -> MessageResponse:
        session = await self.auth_repo.get_session_by_token_hash(hash_token(payload.refresh_token))
        if session is not None and session.revoked_at is None:
            session.revoked_at = datetime.now(UTC)
            await self.db.commit()
        return MessageResponse(message="Logged out successfully.")

    async def request_password_reset(
        self,
        payload: ForgotPasswordRequest,
    ) -> tuple[MessageResponse, str | None]:
        """Create a hashed password reset token if the user exists.

        Returns a generic message to avoid email enumeration. Email delivery requires
        configuring an SMTP/transactional email provider integration.
        """
        user = await self.user_repo.get_by_email(payload.email, with_profile=False)
        raw_token: str | None = None
        if user is not None and user.is_active:
            raw_token = generate_opaque_token()
            expires_at = datetime.now(UTC) + timedelta(
                minutes=self.settings.PASSWORD_RESET_TOKEN_EXPIRE_MINUTES
            )
            await self.auth_repo.create_password_reset_token(
                user_id=user.id,
                token_hash=hash_token(raw_token),
                expires_at=expires_at,
            )
            await self.db.commit()
            logger.info("Password reset token generated for user_id=%s", user.id)

        return (
            MessageResponse(
                message=(
                    "If an account with that email exists, "
                    "password reset instructions have been generated."
                )
            ),
            raw_token,
        )

    async def reset_password(self, payload: ResetPasswordRequest) -> MessageResponse:
        record = await self.auth_repo.get_password_reset_token(hash_token(payload.token))
        now = datetime.now(UTC)

        if record is None or record.used_at is not None or record.expires_at <= now:
            raise AppError(
                code="INVALID_RESET_TOKEN",
                message="Password reset token is invalid or expired.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        user = await self.user_repo.get_by_id(record.user_id, with_profile=False)
        if user is None or not user.is_active:
            raise AppError(
                code="ACCOUNT_UNAVAILABLE",
                message="User account is no longer active.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        user.password_hash = hash_password(payload.new_password)
        record.used_at = now
        await self.auth_repo.revoke_all_user_sessions(user.id)
        await self.db.commit()
        return MessageResponse(message="Password has been reset successfully.")

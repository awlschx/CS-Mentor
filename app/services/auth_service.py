from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token, hash_password, verify_password
from app.repositories.user_repo import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserRead


class AuthService:
    """认证与账号初始化领域服务."""

    def __init__(self, session: AsyncSession) -> None:
        self.repo = UserRepository(session)

    async def register(self, payload: RegisterRequest) -> TokenResponse:
        if await self.repo.get_by_email(payload.email) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="该邮箱已被注册",
            )
        if await self.repo.get_by_username(payload.username) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="该用户名已被占用",
            )

        user = await self.repo.create_user_with_profile(
            email=payload.email,
            username=payload.username,
            hashed_password=hash_password(payload.password),
            target_role=payload.target_role,
        )
        token = create_access_token(subject=str(user.id))
        return TokenResponse(
            access_token=token,
            expires_in_minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES,
            user=UserRead.model_validate(user),
        )

    async def login(self, payload: LoginRequest) -> TokenResponse:
        user = await self.repo.get_by_account(payload.account)
        if user is None or not verify_password(payload.password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="账号或密码错误",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="账号已被禁用",
            )

        token = create_access_token(subject=str(user.id))
        return TokenResponse(
            access_token=token,
            expires_in_minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES,
            user=UserRead.model_validate(user),
        )

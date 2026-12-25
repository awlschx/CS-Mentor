from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.security import OAuth2PasswordRequestForm

from app.api.deps import CurrentUser, DbSession
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserRead
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["用户认证 (Auth)"])


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="注册新账号并初始化学习画像",
)
async def register(payload: RegisterRequest, session: DbSession) -> TokenResponse:
    return await AuthService(session).register(payload)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="JSON 账号密码登录（支持邮箱或用户名）",
)
async def login(payload: LoginRequest, session: DbSession) -> TokenResponse:
    return await AuthService(session).login(payload)


@router.post(
    "/token",
    summary="OAuth2 表单登录（专供 Swagger /docs 右上角 Authorize 一键授权使用）",
)
async def swagger_oauth_token(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    session: DbSession,
) -> dict[str, str]:
    token_resp = await AuthService(session).login(
        LoginRequest(account=form_data.username, password=form_data.password)
    )
    return {
        "access_token": token_resp.access_token,
        "token_type": token_resp.token_type,
    }


@router.get(
    "/me",
    response_model=UserRead,
    summary="获取当前已登录用户信息",
)
async def read_current_user(current_user: CurrentUser) -> UserRead:
    return UserRead.model_validate(current_user)

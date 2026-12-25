import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    username: str
    is_active: bool
    created_at: datetime


class RegisterRequest(BaseModel):
    email: EmailStr = Field(..., description="注册邮箱")
    username: str = Field(..., min_length=2, max_length=64, description="用户名")
    password: str = Field(..., min_length=6, max_length=128, description="登录密码")
    target_role: str | None = Field(
        default="Agent / 大模型应用开发工程师",
        max_length=100,
        description="目标求职岗位",
    )


class LoginRequest(BaseModel):
    account: str = Field(..., min_length=2, description="用户名或注册邮箱")
    password: str = Field(..., min_length=6, description="登录密码")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int
    user: UserRead

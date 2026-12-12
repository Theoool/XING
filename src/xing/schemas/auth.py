"""认证相关的请求/响应模型。"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from xing.schemas.workspace import WorkspaceOut


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=100)
    #: 不传就用「{display_name} 的工作区」。允许传是因为注册页可以顺带问一句，
    #: 省掉进去以后再改名。
    workspace_name: str | None = Field(default=None, min_length=1, max_length=100)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)
    #: 记住我 = 30 天；否则 12 小时。
    remember: bool = False


class ChangePasswordRequest(BaseModel):
    #: GitHub 注册的账号没有旧密码，此时可不传。
    current_password: str | None = Field(default=None, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class UpdateProfileRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=100)
    avatar_url: str | None = Field(default=None, max_length=500)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    display_name: str
    avatar_url: str | None = None
    email_verified_at: datetime | None = None
    status: str
    created_at: datetime


class WorkspaceMembership(WorkspaceOut):
    """带角色与权限的工作区。

    权限直接下发而不是让前端按 role 再算一遍：两边各存一张表，
    迟早会有一边改了另一边没改，而那种漂移在界面上表现为「按钮能点但 403」。
    """

    role: str
    permissions: list[str]


class MeOut(BaseModel):
    user: UserOut
    workspaces: list[WorkspaceMembership]


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    auth_method: str
    user_agent: str | None = None
    ip: str | None = None
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    #: 当前这条是不是发起请求的这条 —— 界面上标「本机」，且不给「退出」按钮。
    current: bool = False


class AuthProvidersOut(BaseModel):
    """登录页据此决定显示哪些入口。没配 client_id 就不显示 GitHub 按钮。"""

    password: bool = True
    github: bool = False


class OAuthDesktopStartRequest(BaseModel):
    """桌面端一次性回环地址，只允许 127.0.0.1。"""

    redirect_uri: str = Field(min_length=1, max_length=300)


class OAuthDesktopStartOut(BaseModel):
    authorize_url: str


class OAuthDesktopExchangeRequest(BaseModel):
    #: GitHub 回调后，后端签发的一次性票据；不是 session token。
    ticket: str = Field(min_length=20, max_length=200)

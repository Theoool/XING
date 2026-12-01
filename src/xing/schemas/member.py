"""成员与邀请。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr

AssignableRole = Literal["ADMIN", "EDITOR", "VIEWER"]


class MemberOut(BaseModel):
    user_id: UUID
    email: str
    display_name: str
    avatar_url: str | None = None
    role: str
    joined_at: datetime


class MemberRoleUpdate(BaseModel):
    role: AssignableRole


class InviteCreate(BaseModel):
    email: EmailStr
    role: AssignableRole = "EDITOR"


class InviteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    role: str
    created_at: datetime
    expires_at: datetime


class InviteCreatedOut(BaseModel):
    """创建邀请时**只返回这一次**明文链接。

    库里存的是 token 的 SHA-256，列表接口拿不到 token —— 这是刻意的：
    邀请链接等价于「一次性加入凭据」，能重新读出来就意味着任何能看列表的人
    都能替别人加入。
    """

    invite: InviteOut
    link: str


class InviteAcceptedOut(BaseModel):
    workspace_id: UUID
    role: str
    outcome: str

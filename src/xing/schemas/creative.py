"""创作会话与信号的接口契约。

``resolved_count`` / ``signal_count`` 是读数不是状态：会话行里不存这两个数，
每次查询现算。存下来就要维护，而「信号被重新挖过之后计数还是旧的」这种错
不会报错，只会让人不相信界面。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

#: 单次会话能读的资产上限。超过就报错而不是静默截断 —— 截断后用户以为
#: 全读了，实际只读了一半，挖出来的信号少了也没人知道。
MAX_SCOPE_ASSETS = 200


class ScopeIn(BaseModel):
    """资产范围。``ids`` 的含义随 ``mode`` 变：标签 id / 内容 id，``ALL`` 时忽略。"""

    mode: Literal["ALL", "COLLECTION", "TAG", "ASSET"]
    ids: list[UUID] = Field(default_factory=list)


class ScopePreviewOut(BaseModel):
    """创建前的预览：会读到哪些资产、一共几篇。"""

    asset_ids: list[UUID]
    count: int


class SessionCreate(BaseModel):
    #: 必填三项不是形式主义：没有目标，信号会散成「什么都沾一点」；没有受众，
    #: ``why_you`` 无从判断；没有形态，创意只能全是长文。
    goal: str = Field(min_length=1, max_length=500)
    audience: str = Field(min_length=1, max_length=200)
    format: str = Field(min_length=1, max_length=100)
    constraints: dict[str, Any] = Field(default_factory=dict)
    source_scope: ScopeIn


class EvidenceOut(BaseModel):
    asset_id: UUID
    asset_version: int
    quote: str
    #: 现查的标题。标题会改，所以不存进 evidences。
    title: str | None = None


class SignalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    signal_type: str
    text: str
    confidence: float
    evidences: list[EvidenceOut]
    created_at: datetime


class SessionOut(BaseModel):
    id: UUID
    goal: str
    audience: str
    format: str
    status: str
    source_scope: dict[str, Any]
    resolved_count: int
    signal_count: int
    created_at: datetime
    updated_at: datetime


class SessionDetailOut(SessionOut):
    """详情多给一份按类型的信号计数，前端据此决定显示哪几栏。"""

    signal_counts: dict[str, int] = Field(default_factory=dict)

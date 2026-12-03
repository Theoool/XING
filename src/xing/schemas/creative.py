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

from xing.schemas.brief import BriefDoc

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


class IdeaEvidenceOut(BaseModel):
    """一条创意的引用。``signal_id`` 让界面能跳到那条信号，``title`` 是现查的。"""

    signal_id: UUID
    asset_id: UUID
    asset_version: int
    quote: str
    title: str | None = None


class IdeaUpdate(BaseModel):
    """编辑创意。只允许改内容字段，不允许改 status/rank/分数。"""

    title: str | None = Field(default=None, min_length=4, max_length=80)
    one_liner: str | None = Field(default=None, min_length=8, max_length=120)
    thesis: str | None = Field(default=None, min_length=20, max_length=400)
    angle: str | None = Field(default=None, min_length=8, max_length=200)
    why_now: str | None = Field(default=None, min_length=8, max_length=300)
    why_you: str | None = Field(default=None, min_length=10, max_length=400)
    audience: str | None = Field(default=None, min_length=2, max_length=120)
    format: str | None = Field(default=None, min_length=2, max_length=60)
    differentiation: str | None = Field(default=None, min_length=8, max_length=300)
    risk: str | None = Field(default=None, min_length=6, max_length=300)
    first_step: str | None = Field(default=None, min_length=6, max_length=300)
    asset_gap: str | None = Field(default=None, max_length=300)


class IdeaReject(BaseModel):
    reason_code: Literal[
        "NOT_MY_ANGLE",
        "TOO_GENERIC",
        "NO_EVIDENCE",
        "ALREADY_WRITTEN",
        "NOT_TIMELY",
        "TOO_HARD",
        "OTHER",
    ]
    reason_text: str | None = Field(default=None, max_length=1000)


class CreativeBriefOut(BaseModel):
    id: UUID
    idea_id: UUID
    content_id: UUID | None
    conversation_id: UUID | None
    brief_message_id: UUID | None
    brief: BriefDoc
    status: str
    created_at: datetime


class CreativeFeedbackOut(BaseModel):
    """一次采纳 / 拒绝 / 编辑的留痕。历史只追加，不覆盖。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    idea_id: UUID
    action: str
    reason_code: str | None
    reason_text: str | None
    edited_fields: dict[str, Any]
    created_by: UUID | None
    created_at: datetime


class IdeaOut(BaseModel):
    """一条创意下注。13 个内容字段里 ``asset_gap`` 可以为空（材料够写时）。"""

    id: UUID
    session_id: UUID
    idea_type: str
    #: 按出题权重排的位次，1 最靠前。
    rank: int
    title: str
    one_liner: str
    thesis: str
    angle: str
    why_now: str
    why_you: str
    audience: str
    format: str
    evidence_refs: list[IdeaEvidenceOut]
    source_asset_ids: list[UUID]
    asset_gap: dict[str, Any] | None
    differentiation: str
    risk: str
    first_step: str
    #: 来源数加权算出的「站不站得住」。
    fit_score: int
    #: 与旧作的向量距离。是文本距离，不是观念新颖度 —— 它只回答
    #: 「你说的还是上次那套话吗」。
    novelty_score: int
    risk_score: int
    effort_score: int
    #: {signal_ids, types}，由引文反推，用来解释「这条题为什么排在这里」。
    basis: dict[str, Any]
    status: str
    created_at: datetime

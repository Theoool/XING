"""选题决策账本的请求 / 响应模型（``audience_questions`` / ``topic_cards``）。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

CardOrigin = Literal["DEMAND", "ASSET", "TRIGGER"]
CardStatusLiteral = Literal[
    "SUGGESTED", "SHORTLISTED", "SELECTED", "SPIKED", "EXPIRED", "ARCHIVED"
]
QuestionStatusLiteral = Literal["OPEN", "ANSWERED", "ARCHIVED"]
QuestionSourceLiteral = Literal[
    "MANUAL", "COMMENT", "DM", "SEARCH", "SIGNAL", "DISCUSSION", "OTHER"
]
#: 受众问题的来源归属：self = 自己的号（读者直接问我）；competitor = 对标号。
QuestionOwnerLiteral = Literal["self", "competitor"]


# ------------------------------------------------------------------ questions


class AudienceQuestionCreate(BaseModel):
    """录一条受众问题。同一个问题（归一化后）再录一次只累加 frequency。"""

    question: str = Field(min_length=2, max_length=500, description="受众的问题原文")
    audience: str | None = Field(default=None, max_length=200, description="谁在问（人群/场景）")
    source: QuestionSourceLiteral = "MANUAL"
    source_ref: dict[str, Any] = Field(default_factory=dict)


class AudienceQuestionUpdate(BaseModel):
    status: QuestionStatusLiteral


class AudienceQuestionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    question: str
    audience: str | None = None
    source: str
    source_ref: dict[str, Any] = Field(default_factory=dict)
    frequency: int
    status: str
    first_asked_at: datetime
    last_asked_at: datetime
    created_at: datetime


# ------------------------------------------------------------------ cards


class TopicCardCreate(BaseModel):
    """建一张选题卡。

    ``judgment`` 是必填——一张没有判断的卡只是「一个标题」，正是这套东西要消灭的。
    """

    origin: CardOrigin
    title: str = Field(min_length=2, max_length=200)
    judgment: str = Field(
        min_length=4,
        max_length=600,
        description="一句可被反驳的判断（不是「XX 事件分析」）",
    )
    counter: str | None = Field(default=None, max_length=600, description="反方 / 最常见误读")
    boundary: str | None = Field(default=None, max_length=600, description="什么条件下不成立")
    stakes: str | None = Field(default=None, max_length=600, description="对读者意味着什么")
    audience: str | None = Field(default=None, max_length=300)
    why_me: str | None = Field(default=None, max_length=600, description="为什么是我写")
    why_now: str | None = Field(default=None, max_length=600, description="为什么是现在")
    pillar_id: str | None = Field(default=None, max_length=100)
    series_id: UUID | None = Field(default=None, description="挂进哪个系列（topic_series）")
    scheduled_for: date | None = Field(default=None, description="排期日（YYYY-MM-DD）")
    question_id: UUID | None = Field(default=None, description="回答的受众问题（DEMAND 必填）")
    evidence_need: list[str] = Field(default_factory=list, max_length=20)
    expires_at: datetime | None = Field(
        default=None, description="省略时：TRIGGER 默认 +72h，其余不过期"
    )
    dedupe_key: str | None = Field(default=None, max_length=200)
    origin_ref: dict[str, Any] = Field(default_factory=dict)


class TopicCardUpdate(BaseModel):
    """状态流转（PATCH）。``SELECTED`` 不在这里——它只能走 ``/promote``。"""

    status: CardStatusLiteral
    reason: str | None = Field(default=None, max_length=600, description="放弃原因（SPIKED）")


class TopicCardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    origin: str
    dedupe_key: str
    origin_ref: dict[str, Any] = Field(default_factory=dict)
    question_id: UUID | None = None
    pillar_id: str | None = None
    series_id: UUID | None = None
    title: str
    judgment: str
    counter: str | None = None
    boundary: str | None = None
    stakes: str | None = None
    audience: str | None = None
    why_me: str | None = None
    why_now: str | None = None
    evidence_need: list[str] = Field(default_factory=list)
    status: str
    spike_reason: str | None = None
    expires_at: datetime | None = None
    scheduled_for: date | None = None
    score: float | None = None
    score_reason: dict[str, Any] = Field(default_factory=dict)
    expand_task_id: UUID | None = None
    decided_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class TopicCardPromoteOut(BaseModel):
    """``POST /cards/{id}/promote`` 的结果：卡已选定，七环的第一个任务已排。"""

    card: TopicCardOut
    task_id: UUID
    task_type: str = "expand_topics"


# ------------------------------------------------------------------ health


class HealthWarningOut(BaseModel):
    code: str
    message: str
    value: float | None = None


class LedgerHealthOut(BaseModel):
    window_days: int
    total: int
    by_origin: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)
    pending: int
    oldest_pending_days: float | None = None
    overdue: int
    hot_dependency: float
    evergreen_share: float
    spike_rate: float | None = None
    warnings: list[HealthWarningOut] = Field(default_factory=list)


__all__ = [
    "AudienceQuestionCreate",
    "AudienceQuestionOut",
    "AudienceQuestionUpdate",
    "CardOrigin",
    "CardStatusLiteral",
    "HealthWarningOut",
    "LedgerHealthOut",
    "QuestionOwnerLiteral",
    "QuestionSourceLiteral",
    "QuestionStatusLiteral",
    "TopicCardCreate",
    "TopicCardOut",
    "TopicCardPromoteOut",
    "TopicCardUpdate",
]

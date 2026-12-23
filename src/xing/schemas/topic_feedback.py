"""反馈回流的响应契约（``GET /topic-ledger/feedback``）。

把「发出去之后发生了什么」折回选题：每张已发布卡的表现、按系列 / 来源 / 栏目
分组的 0–1 分位与有界偏好系数（0.85–1.15）。规则见 ``xing.topics.feedback``。
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class LedgerFeedbackCardOut(BaseModel):
    """一张已经发出去的卡的合并表现（同卡多篇发布取各自最新的成熟快照）。"""

    card_id: UUID
    title: str
    origin: str
    series_id: UUID | None = None
    series_name: str | None = None
    pillar_id: str | None = None
    published_count: int = 0
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0
    saves: int = 0
    engagement_rate: float | None = None
    completion_rate: float | None = None
    #: 0–1 的可比表现分（互动率优先、完读率兜底；没有可比值时为 null）
    performance: float | None = None
    #: 0–1 分位：在账号自己的已发卡里排第几（0.5 = 中位；样本不足时为 null）
    outcome: float | None = None
    last_published_at: datetime | None = None
    platform: str | None = None


class LedgerFeedbackGroupOut(BaseModel):
    """一组（系列 / 来源 / 栏目）的反馈：分位 + Beta 收缩后的有界系数。"""

    key: str
    name: str
    published: int = 0
    outcome: float = 0.5
    factor: float = 1.0


class LedgerFeedbackOut(BaseModel):
    window_days: int
    published_cards: int = 0
    total_views: int = 0
    avg_engagement_rate: float | None = None
    cards: list[LedgerFeedbackCardOut] = Field(default_factory=list)
    by_series: list[LedgerFeedbackGroupOut] = Field(default_factory=list)
    by_origin: list[LedgerFeedbackGroupOut] = Field(default_factory=list)
    by_pillar: list[LedgerFeedbackGroupOut] = Field(default_factory=list)


__all__ = ["LedgerFeedbackCardOut", "LedgerFeedbackGroupOut", "LedgerFeedbackOut"]

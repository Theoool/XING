"""内容缺口视图的响应契约（``GET /topic-ledger/gaps``）。"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class TopicGapItemOut(BaseModel):
    """一条缺口：竞品在问、我还没答。"""

    question_id: UUID
    question: str
    audience: str | None = None
    frequency: int
    last_asked_at: datetime
    #: 与「我的覆盖集」里最像的一条的相似度（低于阈值才进这个列表）
    similarity: float
    #: 出处：评论 id（原样来自 source_ref）
    comment_ids: list[str] = Field(default_factory=list)
    author_id: str | None = None


class TopicGapOut(BaseModel):
    """内容缺口体检：竞品问题总数 / 还开着多少 / 已被我覆盖多少 / 缺口多少。"""

    competitor_total: int
    open: int
    covered: int
    gaps: int
    items: list[TopicGapItemOut] = Field(default_factory=list)


__all__ = ["TopicGapItemOut", "TopicGapOut"]

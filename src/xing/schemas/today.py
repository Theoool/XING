"""今天工作台的聚合响应。"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from xing.schemas.lead import LeadOut
from xing.schemas.topic import TopicOut


class TodayWorkOut(BaseModel):
    """今天页需要的作品摘要，不重复返回完整门禁/任务轨迹。"""

    id: UUID
    origin: str
    stage: str
    stage_label: str
    status: str
    topic_id: UUID | None = None
    content_id: UUID | None = None
    title: str
    progress: float
    next_label: str
    reason: str | None = None
    updated_at: datetime


class WorkspaceTodayOut(BaseModel):
    generated_at: datetime
    works: list[TodayWorkOut]
    topics: list[TopicOut]
    leads: list[LeadOut]


__all__ = ["TodayWorkOut", "WorkspaceTodayOut"]

"""外部事件：外部世界发生了什么。

注意这不等同于选题。一个选题通常由多条事件支撑，
关系在 topic_events 里。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from xing.schemas.lead import LeadVerdictOut

SourceType = Literal["NEWS", "SEARCH", "SOCIAL", "RSS", "API", "MANUAL", "OTHER"]


class EventCluesOut(BaseModel):
    event_id: UUID
    clues: list[LeadVerdictOut] = Field(default_factory=list)


class EventFetchOut(BaseModel):
    event_id: UUID
    status: str
    fetch_status: str
    chars: int = 0
    skipped: bool = False
    reason: str | None = None


class EventIngest(BaseModel):
    source_type: SourceType
    external_id: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1)
    summary: str | None = None
    url: str | None = None
    source_published_at: datetime | None = None
    raw_payload: dict[str, Any] | None = None
    #: 平台与性质只在采集方知道时传。缺省时不覆盖已有值。
    source_platform: str | None = None
    source_kind: str | None = None
    #: ARTICLE / HOT_LIST。为空时不写，保持既有语义。
    feed_kind: str | None = None
    #: 热榜来源的当前名次（1 = 最高）与平台热度值；非热榜来源不传。
    heat_rank: int | None = Field(default=None, ge=1)
    heat_value: float | None = None


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source_type: str
    external_id: str
    title: str
    summary: str | None
    url: str | None
    source_published_at: datetime | None
    discovered_at: datetime
    rss_source_id: UUID | None = None
    source_platform: str | None = None
    source_kind: str | None = None
    fetch_status: str = "SUMMARY_ONLY"


class HotTopicOut(BaseModel):
    event_id: UUID
    title: str
    summary: str | None
    url: str | None
    source_published_at: datetime | None
    discovered_at: datetime
    source_type: str | None = None
    source_kind: str | None = None
    freshness_score: float
    asset_match_score: float
    profile_match_score: float = 0.0
    strategy_match_score: float = 0.0
    style_match_score: float = 0.0
    personal_fit_score: float = 0.0
    final_score: float
    suitable: bool
    fit_reason: str
    matched_asset_ids: list[UUID] = Field(default_factory=list)
    matched_terms: list[str] = Field(default_factory=list)
    match_reasons: list[str] = Field(default_factory=list)
    context_missing: bool = False


class EventIngestResult(BaseModel):
    """created=false 表示命中幂等键，更新了已有记录而不是新建。"""

    created: bool
    event: EventOut

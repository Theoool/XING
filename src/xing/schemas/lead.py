"""发现页线索：同题聚合后的热点 / 匹配线索。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ClusterMemberOut(BaseModel):
    event_id: UUID
    title: str
    summary: str | None
    url: str | None
    source_name: str | None
    source_platform: str | None
    feed_kind: str | None
    heat_rank: int | None
    source_published_at: datetime | None
    discovered_at: datetime


class LeadClusterOut(BaseModel):
    id: UUID
    title: str
    summary: str | None
    representative_event_id: UUID | None
    evidence_url: str | None
    event_count: int
    source_count: int
    platform_count: int
    source_names: list[str] = Field(default_factory=list)
    platforms: list[str] = Field(default_factory=list)
    heat_ranks: dict[str, int] = Field(default_factory=dict)
    first_seen_at: datetime
    last_seen_at: datetime
    hot_score: float
    coverage_score: float
    social_score: float
    velocity_score: float
    freshness_score: float
    asset_match_score: float
    strategy_match_score: float = 0.0
    profile_match_score: float = 0.0
    #: 资产 + 战略 + IP 画像的合并相关性。
    relevance_score: float = 0.0
    #: 展示用综合分：热点看 hot_score，匹配线索看 hot + 相关性。
    match_score: float
    #: 热点排序分：hot 与相关性混合后的最终排序依据。
    rank_score: float = 0.0
    #: STRONG = 强匹配；EXPLORE = 可探索；NONE = 不值得写。
    match_tier: Literal["STRONG", "EXPLORE", "NONE"] = "NONE"
    suitable: bool
    fit_reason: str
    matched_asset_ids: list[UUID] = Field(default_factory=list)
    matched_terms: list[str] = Field(default_factory=list)
    #: 已经调研过（有选题）时回填，前端不再重复发起。

    topic_id: UUID | None = None


class LeadClusterDetail(LeadClusterOut):
    members: list[ClusterMemberOut] = Field(default_factory=list)

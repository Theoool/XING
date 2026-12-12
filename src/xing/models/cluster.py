"""event_clusters：同题聚合的结果表。

一条 cluster 代表「外部世界的同一个事件」，它的成员是 external_events 里
来自不同 RSS 源/平台的报道。发现页的热点线索读这张表，而不是逐条事件。

聚类键只用于增量重建：规则聚类每次重建会先清空窗口内的 ACTIVE cluster，
所以 cluster_key 不是业务身份，不参与跨窗口引用。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class EventCluster(Base):
    __tablename__ = "event_clusters"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="event_clusters_workspace_id_fkey",
        ),
        nullable=False,
    )
    representative_event_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "external_events.id",
            ondelete="SET NULL",
            name="event_clusters_representative_event_id_fkey",
        ),
    )
    #: 稳定键：canonical URL 或规范化标题哈希。仅用于重建时的 upsert/排重。
    cluster_key: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    #: 重建时预分词，读取匹配线索时不再重复 jieba。
    title_tokens: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    summary_tokens: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    source_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    platform_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    #: 来源名列表，例如 ["36氪", "IT之家", "知乎热榜"]。
    source_names: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: 平台列表，例如 ["RSS", "ZHIHU", "WEIBO"]。
    platforms: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: 各平台热榜排名，例如 {"ZHIHU": 3, "WEIBO": 7}。
    heat_ranks: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    strategy_match_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("0")
    )
    profile_match_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("0")
    )
    relevance_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("0")
    )
    rank_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("0")
    )
    coverage_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("0")
    )
    social_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("0")
    )
    velocity_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("0")
    )
    asset_match_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("0")
    )
    hot_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), nullable=False, server_default=text("0")
    )
    #: ACTIVE / COOLING / ARCHIVED
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))
    cluster_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "cluster_key", name="event_clusters_workspace_key"),
        CheckConstraint(
            "status IN ('ACTIVE','COOLING','ARCHIVED')",
            name="event_clusters_status_check",
        ),
        Index(
            "idx_event_clusters_hot",
            "workspace_id",
            "status",
            text("hot_score DESC"),
            text("last_seen_at DESC"),
        ),
        Index(
            "idx_event_clusters_time",
            "workspace_id",
            text("first_seen_at DESC"),
        ),
        Index(
            "idx_event_clusters_rank",
            "workspace_id",
            "status",
            text("rank_score DESC"),
            text("hot_score DESC"),
        ),
        Index(
            "idx_event_clusters_relevance",
            "workspace_id",
            text("relevance_score DESC"),
        ),
        {"comment": "Clustered external events: one row per story, many reports."},
    )

    def __repr__(self) -> str:
        return f"<EventCluster {self.title[:24]!r} events={self.event_count}>"


__all__ = ["EventCluster"]

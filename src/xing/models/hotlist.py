"""热榜源与当前榜单条目。

热榜是**公共数据**：所有用户看到的微博热搜完全一样。所以这两张表没有
``workspace_id``、不开 RLS —— 采集一次，全租户共享。租户私有性由「调研」
动作体现：用户点按钮时，那一条才会被写进该 workspace 的 ``external_events``。

快照策略刻意选了「只保留当前榜单」：页面要的是此刻的 30 条，不是历史。
``prev_rank`` / ``is_new`` 在 upsert 时算好，前端零计算就能出角标。
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class HotlistSource(Base):
    __tablename__ = "hotlist_sources"

    #: newsnow 的 source id，例如 weibo / zhihu / cls。
    platform: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    #: 展示分组：综合 / 科技 / 财经 / 社区 / 视频。
    category: Mapped[str] = mapped_column(Text, nullable=False)

    #: 调研时写进 external_events 的字段：SOCIAL / NEWS。
    source_type: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'NEWS'"))
    #: UGC / MEDIA，对应 external_events.source_kind 的枚举。
    source_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'MEDIA'"))

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    #: worker 的采集协程按它扫到期源。
    next_run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )

    __table_args__ = (
        CheckConstraint("source_type IN ('SOCIAL', 'NEWS')", name="hotlist_sources_type_check"),
        CheckConstraint(
            "source_kind IN ('UGC', 'MEDIA', 'OFFICIAL', 'VESTED', 'UNKNOWN')",
            name="hotlist_sources_kind_check",
        ),
        CheckConstraint("consecutive_failures >= 0", name="hotlist_sources_failures_check"),
        Index("idx_hotlist_sources_order", "sort_order"),
        Index(
            "idx_hotlist_sources_due",
            "next_run_at",
            postgresql_where=text("enabled"),
        ),
    )

    def __repr__(self) -> str:
        return f"<HotlistSource {self.platform!r}>"


class HotlistItem(Base):
    __tablename__ = "hotlist_items"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    platform: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "hotlist_sources.platform",
            ondelete="CASCADE",
            name="hotlist_items_platform_fkey",
        ),
        nullable=False,
    )
    #: 平台内条目 ID，来自 newsnow 的 item.id。标题会变、ID 稳定。
    item_key: Mapped[str] = mapped_column(Text, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 上一轮的名次；None = 本轮新上榜。
    prev_rank: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    #: 解析后的数值热度（万/亿展开）；解析失败为 None。
    heat: Mapped[int | None] = mapped_column(BigInteger)
    #: 原样保留上游文案（"123.4万"），展示优先用它。
    heat_text: Mapped[str | None] = mapped_column(Text)
    is_new: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("platform", "item_key", name="hotlist_items_platform_key_key"),
        CheckConstraint("rank >= 1", name="hotlist_items_rank_check"),
        Index("idx_hotlist_items_platform_rank", "platform", "rank"),
        Index("idx_hotlist_items_seen", "last_seen_at"),
    )

    def __repr__(self) -> str:
        return f"<HotlistItem {self.platform}#{self.rank} {self.title[:24]!r}>"

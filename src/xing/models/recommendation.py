"""推荐位曝光与点击记录（append-only）。

为什么单独一张表而不是复用 ``activity_events``：

* 曝光是「每次推荐列表返回」的批量写，量级远高于用户可见活动；混进活动流会把
  时间线冲成噪声，而活动流里还有 importance 语义，两者不是一种东西。
* 推荐评测要按 ``(workspace, day)`` 去重曝光，需要唯一键与独立的 ``kind`` 维度，
  放进只有 dedupe_key 的活动表只能靠前缀字符串硬凑。

只记 ``IMPRESSION`` / ``CLICK`` 与当时的 source / item_key / event_id / rank / score。
不记用户 id：推荐是工作区级的排序结果，记录是给排序与评测用的，不放个人信息。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class RecommendationEvent(Base):
    __tablename__ = "recommendation_events"

    __table_args__ = (
        CheckConstraint(
            "kind IN ('IMPRESSION','CLICK')",
            name="recommendation_events_kind_check",
        ),
        CheckConstraint(
            "source IN ('ASSET','MATCH','HOT')",
            name="recommendation_events_source_check",
        ),
        UniqueConstraint(
            "workspace_id", "dedupe_key", name="recommendation_events_dedupe_key"
        ),
        Index(
            "idx_recommendation_events_time",
            "workspace_id",
            text("created_at DESC"),
        ),
        Index(
            "idx_recommendation_events_kind_time",
            "workspace_id",
            "kind",
            text("created_at DESC"),
        ),
        Index("idx_recommendation_events_item", "workspace_id", "item_key"),
        {"comment": "Append-only recommendation impressions and clicks for funnel metrics."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="recommendation_events_workspace_id_fkey",
        ),
        nullable=False,
    )
    #: IMPRESSION（推荐列表返回）/ CLICK（点了这张卡）。
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    #: ASSET / MATCH / HOT，与 RecommendationOut.source 同值。
    source: Mapped[str] = mapped_column(Text, nullable=False)
    #: 稳定标识：事件 id 或资产创意 id；删除后仍保留历史埋点。
    item_key: Mapped[str] = mapped_column(Text, nullable=False)
    event_id: Mapped[UUID | None] = mapped_column(Uuid)
    #: 曝光时的位次（1 起）；点击可为空。
    rank: Mapped[int | None] = mapped_column(SmallInteger)
    #: 曝光/点击时的统一分（0~1）。
    score: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    #: ``imp:{day}:{source}:{item_key}`` / ``click:{day}:{source}:{item_key}``。
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)

    def __repr__(self) -> str:
        return f"<RecommendationEvent {self.kind} {self.source}:{self.item_key[:16]}>"

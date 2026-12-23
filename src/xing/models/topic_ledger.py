"""选题决策账本：``audience_questions`` / ``topic_cards`` / ``topic_series``。

这些表是「选题池」的全部持久化形态（设计见 ``docs/TOPIC_DECISION_SYSTEM.md``）：

* ``audience_questions`` —— 需求侧。受众在问什么，被问了几次，答没答。
  同一个问题再次被问只累加 ``frequency``，不新开一行（``question_key`` 唯一）。
* ``topic_cards`` —— 唯一持久化的**决策对象**：一句可被反驳的判断 + 为什么是我
  + 为什么现在 + 什么时候过期。三个来源（需求 / 资产 / 触发）共用一张表，
  靠 ``origin`` + ``dedupe_key`` 区分并幂等。``series_id`` 把它挂进一个长期系列，
  ``scheduled_for`` 是排期日历上的那一天。
* ``topic_series`` —— 长期运营的系列/栏目：一句话定位 + 对应内容支柱 + 每周节奏。

刻意不建的：**簇表**。同一故事的多条事件仍由 ``lead_service.build_groups``
读时归并（``StoryGroup``），``external_events`` 是唯一真值——簇表会漂移、
要合并分裂、要过期清理，还会让「库里的簇」与「实时的事件」变成两套事实。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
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


class TopicSeries(Base):
    """一个能长期运营的系列（栏目）。

    系列不是标签：它回答「这一栏长期替谁解决什么问题、一周几篇」。``topic_cards``
    通过 ``series_id`` 挂进来；排期日历按系列看节奏；反馈回流按系列给出有界偏好
    系数（见 ``xing.topics.feedback``）。``cadence_per_week = 0`` 表示不定量。
    """

    __tablename__ = "topic_series"

    __table_args__ = (
        CheckConstraint(
            "status IN ('ACTIVE','PAUSED','ARCHIVED')", name="topic_series_status_check"
        ),
        CheckConstraint(
            "cadence_per_week >= 0 AND cadence_per_week <= 21",
            name="topic_series_cadence_check",
        ),
        UniqueConstraint("workspace_id", "name", name="topic_series_name_key"),
        Index("idx_topic_series_status", "workspace_id", "status"),
        {"comment": "Topic series: a long-running column with cadence and pillar alignment."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="topic_series_workspace_id_fkey"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    #: 一句话定位：这一栏长期回答什么 / 给谁看。
    description: Mapped[str | None] = mapped_column(Text)
    #: 对齐 ``workspace_briefs.pillars[].id``（text），可选。
    pillar_id: Mapped[str | None] = mapped_column(Text)
    #: ACTIVE / PAUSED / ARCHIVED
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))
    #: 每周节奏：0 = 不定量；上限 21（一天 3 条）。
    cadence_per_week: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="topic_series_created_by_fkey"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    def __repr__(self) -> str:
        return f"<TopicSeries {self.name[:24]!r} {self.status}>"


class AudienceQuestion(Base):
    """一条受众问题（需求侧的一等公民）。"""

    __tablename__ = "audience_questions"

    __table_args__ = (
        CheckConstraint(
            "source IN ('MANUAL','COMMENT','DM','SEARCH','SIGNAL','DISCUSSION','OTHER')",
            name="audience_questions_source_check",
        ),
        CheckConstraint(
            "status IN ('OPEN','ANSWERED','ARCHIVED')",
            name="audience_questions_status_check",
        ),
        CheckConstraint("frequency >= 1", name="audience_questions_frequency_check"),
        Index("audience_questions_key", "workspace_id", "question_key", unique=True),
        Index(
            "idx_audience_questions_status",
            "workspace_id",
            "status",
            text("last_asked_at DESC"),
        ),
        {"comment": "Audience questions (demand side) of the topic ledger."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="audience_questions_workspace_id_fkey",
        ),
        nullable=False,
    )
    #: 问句原文（人写的 / 从评论里摘的）。不改写。
    question: Mapped[str] = mapped_column(Text, nullable=False)
    #: 归一化后的 sha256 去重键：同一问句再被问一次只累加 frequency。
    question_key: Mapped[str] = mapped_column(Text, nullable=False)
    #: 谁在问（人群/场景），可选。
    audience: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'MANUAL'"))
    #: 出处：{content_id, event_id, signal_id...}，原样留给溯源。
    source_ref: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: 被问次数（去重后累加）。
    frequency: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'OPEN'"))
    first_asked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_asked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    def __repr__(self) -> str:
        return f"<AudienceQuestion {self.question[:24]!r} x{self.frequency}>"


class TopicCard(Base):
    """一张选题卡：选题决策账本里唯一的「决策」行。"""

    __tablename__ = "topic_cards"

    __table_args__ = (
        CheckConstraint(
            "origin IN ('DEMAND','ASSET','TRIGGER')", name="topic_cards_origin_check"
        ),
        CheckConstraint(
            "status IN ('SUGGESTED','SHORTLISTED','SELECTED','SPIKED','EXPIRED','ARCHIVED')",
            name="topic_cards_status_check",
        ),
        UniqueConstraint("workspace_id", "dedupe_key", name="topic_cards_dedupe_key"),
        Index("idx_topic_cards_status", "workspace_id", "status"),
        Index("idx_topic_cards_origin", "workspace_id", "origin"),
        Index(
            "idx_topic_cards_expires_at",
            "workspace_id",
            "expires_at",
            postgresql_where=text("expires_at IS NOT NULL"),
        ),
        Index(
            "idx_topic_cards_question",
            "workspace_id",
            "question_id",
            postgresql_where=text("question_id IS NOT NULL"),
        ),
        Index(
            "idx_topic_cards_series",
            "workspace_id",
            "series_id",
            postgresql_where=text("series_id IS NOT NULL"),
        ),
        Index(
            "idx_topic_cards_scheduled",
            "workspace_id",
            "scheduled_for",
            postgresql_where=text("scheduled_for IS NOT NULL"),
        ),
        {"comment": "Topic cards: the persisted decision object of the topic ledger."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="topic_cards_workspace_id_fkey"),
        nullable=False,
    )
    #: DEMAND（受众问题）/ ASSET（自己的母题）/ TRIGGER（热点与线索判定）。
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    #: 同一来源对象的幂等键：``demand:{question_id}`` / ``trigger:{verdict_id}`` ...
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)
    #: 来源的原始标识（question_id / verdict_id / signal_id / event_id），原样留痕。
    origin_ref: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: 这张卡回答的是哪个受众问题（需求侧的轻度 Issue）。
    question_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "audience_questions.id",
            ondelete="SET NULL",
            name="topic_cards_question_id_fkey",
        ),
    )
    #: 属于哪个栏目：对齐 ``workspace_briefs.pillars[].id``（text）。
    pillar_id: Mapped[str | None] = mapped_column(Text)
    #: 挂进哪个长期系列（``topic_series``），可空。
    series_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("topic_series.id", ondelete="SET NULL", name="topic_cards_series_id_fkey"),
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    #: 一句可被反驳的判断——不是「XX 事件分析」，是「这件事真正说明什么」。
    judgment: Mapped[str] = mapped_column(Text, nullable=False)
    #: 反方 / 最常见误读。
    counter: Mapped[str | None] = mapped_column(Text)
    #: 什么条件下这个判断不成立。
    boundary: Mapped[str | None] = mapped_column(Text)
    #: 对读者意味着什么。
    stakes: Mapped[str | None] = mapped_column(Text)
    audience: Mapped[str | None] = mapped_column(Text)
    #: 为什么是我写（母题 / 立场 / 亲历）。
    why_me: Mapped[str | None] = mapped_column(Text)
    #: 为什么是现在（触发器 / 时效窗口）。
    why_now: Mapped[str | None] = mapped_column(Text)
    #: 还缺什么证据（给深入阶段的需求清单）。
    evidence_need: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'SUGGESTED'"))
    #: 放弃原因（SPIKED 的必填项；也是未来偏好先验的负样本）。
    spike_reason: Mapped[str | None] = mapped_column(Text)
    #: 过期时间：TRIGGER 默认 +72h；DEMAND/ASSET 为 NULL（常青）。
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: 排期日（日历上的那一天）；NULL = 还没排期。
    scheduled_for: Mapped[date | None] = mapped_column(Date)
    #: v1 不写分数（留空 = 尚未打分）；v2 打分前必须先过离线评测。
    score: Mapped[Decimal | None] = mapped_column(Numeric(6, 4))
    score_reason: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: promote 时创建的 ``expand_topics`` 任务；同一张卡只会建一次。
    expand_task_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("tasks.id", ondelete="SET NULL", name="topic_cards_expand_task_id_fkey"),
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="topic_cards_created_by_fkey"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    def __repr__(self) -> str:
        return f"<TopicCard {self.origin} {self.status} {self.title[:24]!r}>"

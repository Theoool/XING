"""洞察引擎的两张表：一次创作会话，以及从资产里挖出的信号。

## 为什么信号不是一个「带 asset_id 的行」

PRD 的原表给信号一个 ``asset_id`` 和一个 ``evidence_quote``。但 THEME 的定义是
「同一主题出现在 ≥2 篇资产」—— 也就是说，一条主题信号天生就有两个以上的出处。
硬塞进单列只能二选一：要么把一条信号拆成两行（去重时会丢掉另一行），要么只留
一个出处（「哪两篇在同一件事上说了不同的话」就答不出来，而这正是 H1 里唯一
不退化成本文复述的出题方式）。

所以 ``evidences`` 是数组，数组里每一项都是〔哪篇、哪一版、哪句原文〕。

## 状态机为什么多一个 SIGNALS_READY

挖掘和出题是两次异步任务：前者 p95 <60s，后者 <90s，失败原因也不同。PRD 的
``MINING → GENERATING`` 之间没有停留点，挖完之后界面只能继续显示「正在挖」。
``SIGNALS_READY`` 是那个停留点：信号已经能看，创意还没生成。

``ARCHIVED`` 之后不允许再前进；改意图请新建会话（见 F2-04「回看当时的创意」，
历史不能被改写）。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    Text,
    Uuid,
)
from sqlalchemy import (
    text as sa_text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class ScopeMode:
    """资产范围的四种选法。``COLLECTION`` 暂不可用 —— 见 ``creative_service``。"""

    ALL = "ALL"
    COLLECTION = "COLLECTION"
    TAG = "TAG"
    ASSET = "ASSET"


class SessionStatus:
    DRAFT = "DRAFT"
    #: 已排产，等待或正在挖掘。
    MINING = "MINING"
    #: 信号已产出、创意未生成。PRD 状态机没有这个点，是本表补的停留位。
    SIGNALS_READY = "SIGNALS_READY"
    GENERATING = "GENERATING"
    IDEAS_READY = "IDEAS_READY"
    SELECTED = "SELECTED"
    DRAFTED = "DRAFTED"
    ARCHIVED = "ARCHIVED"


#: 只前向的顺序。索引即「下一步能去哪」，不用另写一张转移表。
NEXT_STATUS: dict[str, tuple[str, ...]] = {
    SessionStatus.DRAFT: (SessionStatus.MINING, SessionStatus.ARCHIVED),
    SessionStatus.MINING: (SessionStatus.SIGNALS_READY, SessionStatus.DRAFT),
    SessionStatus.SIGNALS_READY: (SessionStatus.GENERATING, SessionStatus.ARCHIVED),
    SessionStatus.GENERATING: (SessionStatus.IDEAS_READY, SessionStatus.SIGNALS_READY),
    SessionStatus.IDEAS_READY: (SessionStatus.SELECTED, SessionStatus.ARCHIVED),
    SessionStatus.SELECTED: (SessionStatus.DRAFTED, SessionStatus.IDEAS_READY),
    SessionStatus.DRAFTED: (SessionStatus.ARCHIVED,),
    SessionStatus.ARCHIVED: (),
}

SignalType = Literal[
    "THEME", "POSITION", "TENSION", "GAP", "EVOLUTION", "AUDIENCE_PAIN", "QUESTION"
]

SIGNAL_TYPES: tuple[str, ...] = (
    "THEME",
    "POSITION",
    "TENSION",
    "GAP",
    "EVOLUTION",
    "AUDIENCE_PAIN",
    "QUESTION",
)

#: 一条信号至少要有几个不同资产的出处才算成立。
#:
#: 主题与立场是「反复出现」才算信号，矛盾与演变是「两边都要有出处」。缺口、
#: 受众痛点、疑问只需一处 —— 一处没展开的断言本身就是缺口。
MIN_SOURCES: dict[str, int] = {
    "THEME": 2,
    "POSITION": 2,
    "TENSION": 2,
    "EVOLUTION": 2,
    "GAP": 1,
    "AUDIENCE_PAIN": 1,
    "QUESTION": 1,
}

SIGNAL_TYPE_LABEL: dict[str, str] = {
    "THEME": "主题",
    "POSITION": "立场",
    "TENSION": "矛盾",
    "GAP": "缺口",
    "EVOLUTION": "立场变化",
    "AUDIENCE_PAIN": "受众痛点",
    "QUESTION": "未回答的问题",
}


class CreativeSession(Base):
    __tablename__ = "creative_sessions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('DRAFT','MINING','SIGNALS_READY','GENERATING','IDEAS_READY',"
            "'SELECTED','DRAFTED','ARCHIVED')",
            name="creative_sessions_status_check",
        ),
        CheckConstraint("length(btrim(goal)) > 0", name="creative_sessions_goal_check"),
        CheckConstraint(
            "source_scope ? 'mode' AND source_scope->>'mode' "
            "IN ('ALL','COLLECTION','TAG','ASSET')",
            name="creative_sessions_scope_mode_check",
        ),
        Index(
            "idx_creative_sessions_workspace_updated",
            "workspace_id",
            sa_text("updated_at DESC"),
        ),
        Index(
            "idx_creative_sessions_workspace_status",
            "workspace_id",
            "status",
            sa_text("updated_at DESC"),
        ),
        {
            "comment": (
                'One round of "what should I write next": goal, audience, and the '
                "frozen list of assets it may read."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=sa_text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id", ondelete="CASCADE", name="creative_sessions_workspace_id_fkey"
        ),
        nullable=False,
    )
    created_by: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT", name="creative_sessions_created_by_fkey"),
        nullable=False,
    )
    #: 这次想解决什么。「帮我想选题」不算目标 —— 它不约束任何一条信号。
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    audience: Mapped[str] = mapped_column(Text, nullable=False)
    format: Mapped[str] = mapped_column(Text, nullable=False)
    constraints: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sa_text("'{}'::jsonb")
    )
    #: {mode: ALL|COLLECTION|TAG|ASSET, ids: []}
    source_scope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    #: 创建时解析一次就冻结。挖掘只认这份清单，不重新解析 —— 否则用户看到的
    #: 预览和实际读到的资产会在「预览之后新建了一篇」时分叉，且不报错。
    resolved_asset_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=sa_text("'[]'::jsonb"),
        comment="Frozen at creation so the preview the user saw is what mining reads.",
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=sa_text("'DRAFT'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sa_text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sa_text("now()")
    )


class CreativeSignal(Base):
    __tablename__ = "creative_signals"
    __table_args__ = (
        CheckConstraint(
            "signal_type IN ('THEME','POSITION','TENSION','GAP','EVOLUTION',"
            "'AUDIENCE_PAIN','QUESTION')",
            name="creative_signals_type_check",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="creative_signals_confidence_check"
        ),
        CheckConstraint(
            "jsonb_typeof(evidences) = 'array' AND jsonb_array_length(evidences) >= 1",
            name="creative_signals_evidences_check",
        ),
        Index("idx_creative_signals_session_type", "session_id", "signal_type"),
        # 「这条资产被哪些信号引用过」是跨会话查询，B-tree 查不了数组。
        # 用 jsonb_path_ops：只支持 @> 与 ?，但索引更小，而这里只需要「包含某个
        # asset_id」这一种查法。
        Index(
            "idx_creative_signals_evidences",
            "evidences",
            postgresql_using="gin",
            postgresql_ops={"evidences": "jsonb_path_ops"},
        ),
        {
            "comment": (
                "A creative lead mined from atoms: a recurring theme, a stance, a "
                "contradiction, a gap. Every row carries the atom quotes behind it."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=sa_text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id", ondelete="CASCADE", name="creative_signals_workspace_id_fkey"
        ),
        nullable=False,
    )
    session_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "creative_sessions.id",
            ondelete="CASCADE",
            name="creative_signals_session_id_fkey",
        ),
        nullable=False,
    )
    signal_type: Mapped[str] = mapped_column(Text, nullable=False)
    #: 一句话说清这条线索。列名就是 ``text`` —— 它是内容，不是「文本类型」。
    text: Mapped[str] = mapped_column(Text, nullable=False)
    #: [{asset_id, asset_version, quote}]，至少一条，每条 quote 都是原子引文。
    evidences: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        comment=(
            "[{asset_id, asset_version, quote}]. An array because a theme needs two "
            "assets to be a theme, and a contradiction needs both sides."
        ),
    )
    #: 由出处数量确定性算出，不是模型自评（见 ``creative/signals.py``）。
    confidence: Mapped[Decimal] = mapped_column(
        Numeric(4, 3), nullable=False, server_default=sa_text("0.6")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sa_text("now()")
    )


__all__ = [
    "CreativeSession",
    "CreativeSignal",
    "MIN_SOURCES",
    "NEXT_STATUS",
    "SIGNAL_TYPES",
    "SIGNAL_TYPE_LABEL",
    "ScopeMode",
    "SessionStatus",
    "SignalType",
]

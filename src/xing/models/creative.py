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

from pgvector.sqlalchemy import Vector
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
    #: 选题调研产生的外部证据。没有内容资产时也能开始创作。
    TOPIC = "TOPIC"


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


IdeaType = Literal["TOPIC", "ANGLE", "COMBINE", "CONTRAST", "FORMAT", "REVIVE", "AUDIENCE"]

IDEA_TYPES: tuple[str, ...] = (
    "TOPIC",
    "ANGLE",
    "COMBINE",
    "CONTRAST",
    "FORMAT",
    "REVIVE",
    "AUDIENCE",
)

IDEA_TYPE_LABEL: dict[str, str] = {
    "TOPIC": "新题",
    "ANGLE": "换角度",
    "COMBINE": "拼接",
    "CONTRAST": "自我反驳",
    "FORMAT": "换形态",
    "REVIVE": "旧题新变量",
    "AUDIENCE": "落到人",
}

#: 出题权重（H1 结论，TODO 2.6a）。数字只用于排序和配额，不代表「价值」——
#: 它表达的是**退化成标题复述的概率**：TENSION 来自原文的自相矛盾，几乎不可能
#: 写成标题复述；THEME 反过来，不落到「哪两篇说了不同的话」就一定是复述。
SIGNAL_WEIGHT: dict[str, int] = {
    "TENSION": 5,
    "GAP": 4,
    "EVOLUTION": 3,
    "POSITION": 3,
    "AUDIENCE_PAIN": 3,
    "QUESTION": 2,
    "THEME": 1,
}


class IdeaStatus:
    PROPOSED = "PROPOSED"
    SELECTED = "SELECTED"
    REJECTED = "REJECTED"
    ARCHIVED = "ARCHIVED"


#: 单次会话最多产出多少条。PRD F2-12 是 5–10，上限写在这里而不是提示词里：
#: 提示词是请求，代码才是约束。
MAX_IDEAS_PER_SESSION = 10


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
            "research_mode IN ('ASSET','TOPIC','HYBRID')",
            name="creative_sessions_research_mode_check",
        ),
        CheckConstraint(
            "source_scope ? 'mode' AND source_scope->>'mode' "
            "IN ('ALL','COLLECTION','TAG','ASSET','TOPIC')",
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
    #: 从某条选题调研直接进入创作。为空表示纯资产驱动。
    topic_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("topics.id", ondelete="SET NULL", name="creative_sessions_topic_id_fkey"),
    )
    #: ASSET / TOPIC / HYBRID。TOPIC 模式不要求资产。
    research_mode: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=sa_text("'ASSET'")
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


class CreativeIdea(Base):
    """一条创意下注：可以写、且只有作者能写的那个判断。

    ``basis`` 与 ``rank`` 是 PRD 字段表之外的两列，理由写在 ``0026`` 的
    docstring 里：前者让「这条创意来自矛盾还是主题」可查，后者让出题权重
    在界面上仍然成立。
    """

    __tablename__ = "creative_ideas"
    __table_args__ = (
        CheckConstraint(
            "idea_type IN ('TOPIC','ANGLE','COMBINE','CONTRAST','FORMAT','REVIVE','AUDIENCE')",
            name="creative_ideas_type_check",
        ),
        CheckConstraint(
            "status IN ('PROPOSED','SELECTED','REJECTED','ARCHIVED')",
            name="creative_ideas_status_check",
        ),
        CheckConstraint(
            "fit_score BETWEEN 0 AND 100 AND novelty_score BETWEEN 0 AND 100 "
            "AND risk_score BETWEEN 0 AND 100 AND effort_score BETWEEN 0 AND 100",
            name="creative_ideas_score_check",
        ),
        CheckConstraint(
            "jsonb_typeof(evidence_refs) = 'array' "
            "AND jsonb_array_length(evidence_refs) >= 1",
            name="creative_ideas_evidence_check",
        ),
        CheckConstraint(
            "jsonb_typeof(source_asset_ids) = 'array' "
            "AND jsonb_array_length(source_asset_ids) >= 1",
            name="creative_ideas_sources_check",
        ),
        CheckConstraint(
            "length(btrim(title)) > 0 AND length(btrim(one_liner)) > 0 "
            "AND length(btrim(thesis)) > 0 AND length(btrim(angle)) > 0 "
            "AND length(btrim(why_now)) > 0 AND length(btrim(why_you)) > 0 "
            "AND length(btrim(audience)) > 0 AND length(btrim(format)) > 0 "
            "AND length(btrim(differentiation)) > 0 AND length(btrim(risk)) > 0 "
            "AND length(btrim(first_step)) > 0",
            name="creative_ideas_text_check",
        ),
        Index("idx_creative_ideas_session_status", "session_id", "status", "rank"),
        Index(
            "idx_creative_ideas_workspace_created",
            "workspace_id",
            sa_text("created_at DESC"),
        ),
        Index(
            "idx_creative_ideas_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        {
            "comment": (
                "A creative bet: a judgement the author can write next, with the "
                "signal quotes behind it and a deterministic rank."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=sa_text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id", ondelete="CASCADE", name="creative_ideas_workspace_id_fkey"
        ),
        nullable=False,
    )
    session_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "creative_sessions.id",
            ondelete="CASCADE",
            name="creative_ideas_session_id_fkey",
        ),
        nullable=False,
    )
    idea_type: Mapped[str] = mapped_column(Text, nullable=False)
    #: 1 是最该写的那条。出题权重（TENSION > GAP > … > THEME）落库，不现算。
    rank: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        comment=(
            "Position by signal weight (TENSION > GAP > ... > THEME), stored so the "
            "board cannot reorder itself per endpoint."
        ),
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    one_liner: Mapped[str] = mapped_column(Text, nullable=False)
    thesis: Mapped[str] = mapped_column(Text, nullable=False)
    angle: Mapped[str] = mapped_column(Text, nullable=False)
    why_now: Mapped[str] = mapped_column(Text, nullable=False)
    why_you: Mapped[str] = mapped_column(Text, nullable=False)
    audience: Mapped[str] = mapped_column(Text, nullable=False)
    format: Mapped[str] = mapped_column(Text, nullable=False)
    #: [{signal_id, asset_id, asset_version, quote}]，至少一条，quote 是信号引文。
    evidence_refs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        comment=(
            "[{signal_id, asset_id, asset_version, quote}]. Every quote must equal an "
            "evidence quote of the cited signal."
        ),
    )
    #: 由 evidence_refs 反推，不由模型声明。
    source_asset_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=sa_text("'[]'::jsonb"),
        comment="Derived from evidence_refs: assets named without a quote do not count.",
    )
    #: {"missing": "..."}；材料够写时为 NULL。
    asset_gap: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    differentiation: Mapped[str] = mapped_column(Text, nullable=False)
    risk: Mapped[str] = mapped_column(Text, nullable=False)
    first_step: Mapped[str] = mapped_column(Text, nullable=False)
    #: 由来源数与引文数确定性算出（见 ``creative/ideas.py``）。
    fit_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    #: 由与旧作的向量距离算出，不让模型自评 —— 模型没有时间感知。
    novelty_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    #: 模型估计，只用于排序参考。
    risk_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    effort_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    #: {"signal_ids": [...], "types": [...]}，由引文反推。
    basis: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=sa_text("'{}'::jsonb"),
        comment=(
            "{signal_ids, types}, derived from evidence_refs rather than declared by "
            "the model: self-reported sourcing is self-graded weighting."
        ),
    )
    #: title + thesis。会话内与近 90 天跨会话去重都用它算距离。
    embedding: Mapped[list[float]] = mapped_column(
        Vector(1024),
        nullable=False,
        comment=(
            "Title + thesis. Used for same-idea detection within a session and across "
            "the last 90 days."
        ),
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=sa_text("'PROPOSED'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sa_text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sa_text("now()")
    )


class FeedbackAction:
    ACCEPT = "ACCEPT"
    REJECT = "REJECT"
    EDIT = "EDIT"


class CreativeBrief(Base):
    """选中创意后的创作简报。一个创意只保留一份当前简报。"""

    __tablename__ = "creative_briefs"
    __table_args__ = (
        UniqueConstraint(
            "idea_id", name="creative_briefs_idea_id_key"
        ),
        CheckConstraint(
            "status IN ('DRAFT','READY','ARCHIVED')",
            name="creative_briefs_status_check",
        ),
        Index("idx_creative_briefs_workspace", "workspace_id", sa_text("created_at DESC")),
        Index("idx_creative_briefs_content", "content_id"),
        Index("idx_creative_briefs_conversation", "conversation_id"),
        {
            "comment": (
                "The executable brief produced from a selected creative idea; one "
                "current brief per idea."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=sa_text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="creative_briefs_workspace_id_fkey",
        ),
        nullable=False,
    )
    idea_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "creative_ideas.id",
            ondelete="CASCADE",
            name="creative_briefs_idea_id_fkey",
        ),
        nullable=False,
    )
    content_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "contents.id",
            ondelete="SET NULL",
            name="creative_briefs_content_id_fkey",
        ),
    )
    conversation_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "conversations.id",
            ondelete="SET NULL",
            name="creative_briefs_conversation_id_fkey",
        ),
    )
    brief_message_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "conversation_messages.id",
            ondelete="SET NULL",
            name="creative_briefs_brief_message_id_fkey",
        ),
    )
    brief: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        comment=(
            "reader / thesis / argument_route[] / must_use_evidence[] / "
            "counter_views[] / expected_conclusion / length."
        ),
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=sa_text("'DRAFT'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sa_text("now()")
    )
    #: 最后一次改动的时间。模型生成时等于 created_at，人工改过之后才往后走。
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sa_text("now()")
    )


class CreativeFeedback(Base):
    """对创意的采纳/拒绝/编辑记录。append-only，当前状态另存 creative_ideas。"""

    __tablename__ = "creative_feedback"
    __table_args__ = (
        CheckConstraint(
            "action IN ('ACCEPT','REJECT','EDIT')",
            name="creative_feedback_action_check",
        ),
        Index(
            "idx_creative_feedback_idea",
            "idea_id",
            sa_text("created_at DESC"),
        ),
        Index(
            "idx_creative_feedback_workspace",
            "workspace_id",
            sa_text("created_at DESC"),
        ),
        Index(
            "idx_creative_feedback_workspace_action_created",
            "workspace_id",
            "action",
            sa_text("created_at DESC"),
        ),
        {
            "comment": (
                "Append-only accept/reject/edit feedback; the current idea status is "
                "stored on creative_ideas."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=sa_text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="creative_feedback_workspace_id_fkey",
        ),
        nullable=False,
    )
    idea_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "creative_ideas.id",
            ondelete="CASCADE",
            name="creative_feedback_idea_id_fkey",
        ),
        nullable=False,
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)
    reason_code: Mapped[str | None] = mapped_column(Text)
    reason_text: Mapped[str | None] = mapped_column(Text)
    edited_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=sa_text("'{}'::jsonb"),
        comment="Fields the user edited before accepting; empty when untouched.",
    )
    created_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="creative_feedback_created_by_fkey"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sa_text("now()")
    )


__all__ = [
    "CreativeIdea",
    "FeedbackAction",
    "CreativeFeedback",
    "CreativeBrief",
    "CreativeSession",
    "CreativeSignal",
    "IDEA_TYPES",
    "IDEA_TYPE_LABEL",
    "MAX_IDEAS_PER_SESSION",
    "MIN_SOURCES",
    "NEXT_STATUS",
    "SIGNAL_TYPES",
    "SIGNAL_TYPE_LABEL",
    "SIGNAL_WEIGHT",
    "IdeaStatus",
    "IdeaType",
    "ScopeMode",
    "SessionStatus",
    "SignalType",
]

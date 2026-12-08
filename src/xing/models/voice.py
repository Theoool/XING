"""创作者风格资产：``creator_voices`` / ``creator_voice_versions`` /
``style_exemplars`` / ``style_feedback_events``。

和 ``ip_profiles`` 是同一个模式：主行只放「谁、哪一档、指针」，内容全在版本
快照里。区别在于 ``ip_profiles`` 回答「我是谁」，这里回答「我怎么说」——
两件事的更新频率不同，混在一张表里会让改一次简介就产生一次风格版本。

## 为什么 ``kind`` 与 ``content_type`` 一起做唯一键

标题风格和正文风格不是同一种东西：正文学句长与段落节奏，标题学字数分布与
实体密度。用同一份档案会让「标题短、正文长」互相抵消。``kind`` 把两者分开，
``content_type`` 把同一作者的不同文体分开（深度长文 / 个人叙事）。

## 为什么 ``text`` 有长度上限

范文是**切片**，不是全文副本。存全文既有版权问题，也会让风格检索变成一个
内容检索——而这里要的恰好是「脱离内容看语气」。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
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

#: ``StyleExemplar`` 里有一列就叫 ``text``，它会在类体内遮蔽同名的 SQL 构造函数。
#: 先在模块层把默认值算好，类体里就不会再调用 ``text()``。
_NOW = text("now()")

#: ``StyleExemplar.text`` 会遮蔽 ``text()``，索引条件先算好。
_EMBEDDING_NOT_NULL = text("embedding IS NOT NULL")


class CreatorVoice(Base):
    """一档风格：``workspace × kind × content_type``。"""

    __tablename__ = "creator_voices"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="creator_voices_workspace_id_fkey"),
        nullable=False,
    )
    #: BODY / TITLE。标题与正文分开学，理由见模块 docstring。
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'BODY'"))
    #: 文体档位。``GENERAL`` 是兜底：样本不够分裂时只用它。
    content_type: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'GENERAL'")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))
    #: 参与过指纹计算的正文篇数。分裂变体的门槛用的就是它。
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    #: 指向 ``creator_voice_versions.version_number``。只有 service 在行锁内推进。
    #: 初始值必须是 0：第一次重算要从 v1 开始，而不是先造一个空指针的 v2。
    current_version_number: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    #: 用户手动锁定的字段名。自动学习不许覆盖它们，否则「我明确说过不要」会被
    #: 一次批量重算悄悄改回去。
    locked_fields: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    lock_version: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "kind", "content_type", name="creator_voices_scope_key"),
        CheckConstraint("kind IN ('BODY','TITLE')", name="creator_voices_kind_check"),
        CheckConstraint("status IN ('ACTIVE','ARCHIVED')", name="creator_voices_status_check"),
        {
            "comment": (
                "One style slot per workspace × kind × content_type. "
                "Content lives in versions."
            )
        },
    )

    def __repr__(self) -> str:
        return f"<CreatorVoice {self.kind}/{self.content_type} v{self.current_version_number}>"


class CreatorVoiceVersion(Base):
    """不可变快照。只有 INSERT —— 审计能成立的前提和 ``ip_profile_versions`` 一致。"""

    __tablename__ = "creator_voice_versions"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id", ondelete="CASCADE", name="creator_voice_versions_workspace_id_fkey"
        ),
        nullable=False,
    )
    voice_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "creator_voices.id", ondelete="CASCADE", name="creator_voice_versions_voice_id_fkey"
        ),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 量化指标。形状见 ``xing.style.measure``；``_meta`` 里锁着分词与归一化版本。
    fingerprint: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: 可执行约束：``banned`` / ``avoid_patterns`` / ``habits``。由 LLM 归纳，
    #: 但每条都必须能落到一个具体指向上（禁用词、句式），不写形容词。
    rules: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    confidence: Mapped[Decimal] = mapped_column(
        Numeric(3, 2), nullable=False, server_default=text("0.00")
    )
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    #: 这一版从哪些东西来：文章 id、被消费的反馈事件数、生成方式。
    derived_from: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint("voice_id", "version_number", name="creator_voice_versions_no"),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="creator_voice_versions_conf_check"
        ),
        {
            "comment": (
                "Immutable style snapshots. INSERT only — this is what makes the audit hold."
            )
        },
    )


class StyleExemplar(Base):
    """范文切片。只存 ≤400 字，出处用 ``content_id`` 指针，不复制全文。"""

    __tablename__ = "style_exemplars"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="style_exemplars_workspace_id_fkey"),
        nullable=False,
    )
    version_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "creator_voice_versions.id",
            ondelete="CASCADE",
            name="style_exemplars_version_id_fkey",
        ),
        nullable=False,
    )
    content_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("contents.id", ondelete="SET NULL", name="style_exemplars_content_id_fkey"),
    )
    #: OPENING / TRANSITION / CLOSING / TITLE_SET。装配时每种至少取一段，
    #: 否则「像他」只体现在开头。
    role: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 只用于去重/聚类，不解释成「风格相似度」。可空：向量化失败时档案照常可用。
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1024))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=_NOW
    )

    __table_args__ = (
        CheckConstraint(
            "role IN ('OPENING','TRANSITION','CLOSING','TITLE_SET')",
            name="style_exemplars_role_check",
        ),
        CheckConstraint("char_count BETWEEN 40 AND 400", name="style_exemplars_len_check"),
        Index("style_exemplars_version", "version_id", "role"),
        Index(
            "style_exemplars_vec",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_where=_EMBEDDING_NOT_NULL,
        ),
        {
            "comment": (
                "Short excerpts only (≤400 chars) with a content pointer — never full copies."
            )
        },
    )


class StyleFeedbackEvent(Base):
    """一条反馈事件。**append-only**：这是学习信号，不是配置。

    为什么不直接改档案：一次误改（用户在纠正事实，不是在矫正语气）如果立刻
    写进 fingerprint，整个模型就被一条噪声拉偏，而且不可追溯。事件先入池，
    攒够一批由 ``derive_voice`` 一次性消费。
    """

    __tablename__ = "style_feedback_events"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id", ondelete="CASCADE", name="style_feedback_events_workspace_id_fkey"
        ),
        nullable=False,
    )
    voice_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "creator_voices.id", ondelete="CASCADE", name="style_feedback_events_voice_id_fkey"
        ),
    )
    content_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "contents.id", ondelete="SET NULL", name="style_feedback_events_content_id_fkey"
        ),
    )
    #: USER_REVISION / EXPLICIT / REJECTED_DRAFT / SELECTION
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    #: VOICE / TONE / STRUCTURE / FACT / CONTENT / PLATFORM / UNKNOWN
    edit_type: Mapped[str] = mapped_column(Text, nullable=False)
    #: sentence / paragraph / document
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    #: 可读的信号名，例如 ``prefer_concrete_expression``。
    signal: Mapped[str] = mapped_column(Text, nullable=False)
    before_text: Mapped[str | None] = mapped_column(Text)
    after_text: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[Decimal] = mapped_column(
        Numeric(3, 2), nullable=False, server_default=text("0.50")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'PENDING'"))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "origin IN ('USER_REVISION','EXPLICIT','REJECTED_DRAFT','SELECTION')",
            name="style_feedback_origin_check",
        ),
        CheckConstraint(
            "edit_type IN ('VOICE','TONE','STRUCTURE','FACT','CONTENT','PLATFORM','UNKNOWN')",
            name="style_feedback_type_check",
        ),
        CheckConstraint(
            "status IN ('PENDING','CONSUMED','REJECTED')",
            name="style_feedback_status_check",
        ),
        Index("style_feedback_pending", "workspace_id", "status", text("created_at DESC")),
        {
            "comment": (
                "Append-only learning signals. Never written back into a profile directly."
            )
        },
    )


__all__ = [
    "CreatorVoice",
    "CreatorVoiceVersion",
    "StyleExemplar",
    "StyleFeedbackEvent",
]

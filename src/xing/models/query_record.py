"""``query_records`` 的 ORM 映射：一次用户意图的完整闭环。

## 它记什么，不记什么

记：**谁**（``origin_type`` / ``origin_id`` / ``actor_id``）在**什么范围**里
（``scope``）用什么**计划**（``plan``）问了**什么**（``intent_*``），拿到了
**哪几条分块**（``hits``），以及那份结果在**什么数据状态**下成立（``snapshot``）。

不记：结论、摘要、答案正文。那些属于 ``conversations`` / ``contents``。
把结论也塞进来，这张表就会长成「复杂记忆系统」——而它只是一个查询台账。

## 为什么 ``hits`` 是 JSONB 而不是子表

判断依据是**要不要 join**：本期只需要「按次整取结果」，不需要「某分块被引用过
多少次」。后者该离线物化成统计表，不该在热路径上维护明细。JSONB 在这里更省：
一行写一次，读永远整取。

## 只增不改，唯一例外是 ``outcome``

写入即事实，不更新。唯一的例外是结局：ASK 的回答在生成时只能是 ``HIT`` /
``EMPTY``，要等用户点了「保存为资产」才知道最后变成了 ``SAVED_AS_ASSET``。
这个回填只能发生在 ``save_answer_as_asset`` 里，见 ``query_record_service``。
"""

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
    SmallInteger,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base

#: 意图类型。规则判定，见 ``query_record_service.classify_intent``。
INTENT_KINDS = ("LOOKUP", "SYNTHESIZE", "COMPARE", "VERIFY", "DRAFT_INPUT")
#: 入口类型。``DRAFT`` / ``CREATIVE`` 现在没有写入方，留给 S2 的创作会话。
ORIGIN_TYPES = ("ASK", "SEARCH", "DRAFT", "CREATIVE")
#: 结局。``REUSED`` 与 ``SAVED_AS_ASSET`` 是终态，``HIT`` / ``EMPTY`` 是初值。
OUTCOMES = ("HIT", "EMPTY", "REUSED", "SAVED_AS_ASSET", "ABANDONED")


def _in_clause(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


class QueryRecord(Base):
    __tablename__ = "query_records"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="query_records_workspace_id_fkey",
        ),
        nullable=False,
    )

    #: ASK / SEARCH / DRAFT / CREATIVE / AGENT
    origin_type: Mapped[str] = mapped_column(Text, nullable=False)
    #: conversation_id / content_id / session_id。软关联，刻意不建外键 ——
    #: 会话被删了，「某天问过这个问题」这个事实仍然该留着。
    origin_id: Mapped[UUID | None] = mapped_column(Uuid)
    actor_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="query_records_actor_id_fkey"),
    )

    #: LOOKUP / SYNTHESIZE / COMPARE / VERIFY / DRAFT_INPUT
    intent_kind: Mapped[str] = mapped_column(Text, nullable=False)
    #: 用户原话，不做任何改写 —— 归一化后的版本会丢信息，原话是回溯的唯一依据。
    intent_text: Mapped[str] = mapped_column(Text, nullable=False)
    #: 六步规则归一化后的文本，用于 trigram 近似匹配。
    intent_norm: Mapped[str] = mapped_column(Text, nullable=False)
    #: sha256(intent_norm)，L1 等值匹配。存十六进制字符串而不是 bytea：
    #: 它只在等值比较和日志里出现，人类可读比省 32 字节重要。
    intent_hash: Mapped[str] = mapped_column(Text, nullable=False)

    #: {type: WORKSPACE|COLLECTION|ASSET, ids: []}
    scope: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: {arms: [VEC, FTS], k, min_score, kinds, cross_source_fusion}
    plan: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    #: [{chunk_id, source_type, source_id, score, hit_path, rank}]
    hits: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    hit_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))

    #: {max_updated_at, chunk_count, archived_count, deleted_count, scope_hash,
    #:  knowledge_max_updated_at, knowledge_chunk_count}
    snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    #: HIT / EMPTY / REUSED / SAVED_AS_ASSET / ABANDONED
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    #: 复用自哪一条。只有 REUSED 才允许非空。
    reuse_of: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("query_records.id", ondelete="SET NULL", name="query_records_reuse_of_fkey"),
    )

    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    embed_ms: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            _in_clause("intent_kind", INTENT_KINDS), name="query_records_intent_kind_check"
        ),
        CheckConstraint(_in_clause("outcome", OUTCOMES), name="query_records_outcome_check"),
        CheckConstraint(
            _in_clause("origin_type", ORIGIN_TYPES), name="query_records_origin_type_check"
        ),
        # 「复用自某条」与「结局是复用」必须同时成立，否则统计会把新查询算成复用。
        CheckConstraint(
            "reuse_of IS NULL OR outcome = 'REUSED'",
            name="query_records_reuse_check",
        ),
        # jsonb_typeof 不是 array 时，应用层按列表处理会直接抛异常。
        CheckConstraint("jsonb_typeof(hits) = 'array'", name="query_records_hits_array_check"),
        Index("idx_query_records_ws_created", "workspace_id", text("created_at DESC")),
        Index("idx_query_records_ws_hash", "workspace_id", "intent_hash", text("created_at DESC")),
        Index("idx_query_records_ws_kind", "workspace_id", "intent_kind", text("created_at DESC")),
        Index(
            "idx_query_records_workspace_outcome_created",
            "workspace_id",
            "outcome",
            text("created_at DESC"),
        ),
        # L2 的近似匹配走 trigram。写成 postgresql_ops 而不是手写 SQL，是为了让
        # 这份声明和迁移里建出来的索引完全一致 —— 否则 ``alembic check`` 每次都会
        # 提议「删掉一个模型里没有的索引」。
        Index(
            "idx_query_records_ws_trgm",
            "intent_norm",
            postgresql_using="gin",
            postgresql_ops={"intent_norm": "gin_trgm_ops"},
        ),
        {
            "comment": (
                "One row per user intent: who asked what, in which scope, with which "
                "plan, which chunks came back, and the data snapshot that made that "
                "result valid. Written on every query, read only when reuse is enabled."
            )
        },
    )


__all__ = ["INTENT_KINDS", "ORIGIN_TYPES", "OUTCOMES", "QueryRecord"]

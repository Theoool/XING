"""内容资产的两个附属模型：检索分块与审计事件。

为什么不是把 chunk 放进 ``contents``：
- 一篇资产有多个版本，每个版本有多个 chunk；
- chunk 是 worker 的派生产物，生命周期跟版本走；
- 向量维度写死在列类型里，换 embedding 必须是迁移，不是改环境变量。

为什么审计事件单独一张表：
- ``contents`` 只保留当前状态，回答不了「谁在什么时候把它标成 READY」；
- ``asset_events`` 是 append-only，不参与业务状态推导；
- 未来可承接导入、分类、变体、关系等事件，不需要每加一个动作就加一列。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base

#: 与 knowledge_chunks 保持同一套分词约定：应用侧先分词，tsv 只按空格切开。
_TSV_SQL = "to_tsvector('simple', coalesce(content_tokens, content))"


class ContentChunk(Base):
    """一篇资产某个版本的一个检索分块。"""

    __tablename__ = "content_chunks"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="content_chunks_workspace_id_fkey",
        ),
        nullable=False,
    )
    content_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "contents.id",
            ondelete="CASCADE",
            name="content_chunks_content_id_fkey",
        ),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    #: 应用侧分词结果，空格连接；NULL 表示尚未分词，tsv 退回原文匹配。
    content_tokens: Mapped[str | None] = mapped_column(
        Text,
        comment=(
            "Whitespace-joined tokens from the app-side segmenter. NULL falls back "
            "to raw content in tsv."
        ),
    )
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(1024), nullable=False)
    tsv: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(_TSV_SQL, persisted=True),
        comment="Generated from content_tokens so simple config sees one Chinese word per token.",
    )
    extra_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint(
            "content_id",
            "version_number",
            "seq",
            name="content_chunks_content_id_version_seq_key",
        ),
        Index("idx_content_chunks_workspace", "workspace_id"),
        Index(
            "content_chunks_vec_idx",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("content_chunks_tsv_idx", "tsv", postgresql_using="gin"),
        {"comment": ("Retrieval unit for generated content assets; one version split into "
                     "seq-ordered pieces.")},
    )


class AssetEvent(Base):
    """资产审计事件。append-only，不参与状态推导。"""

    __tablename__ = "asset_events"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="asset_events_workspace_id_fkey",
        ),
        nullable=False,
    )
    content_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "contents.id",
            ondelete="CASCADE",
            name="asset_events_content_id_fkey",
        ),
        nullable=False,
    )
    #: CREATED / VERSION_ADDED / READY / ARCHIVED / IMPORTED / CLASSIFIED /
    #: LINKED / EXPORTED / TRASHED / RESTORED_FROM_TRASH
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="asset_events_actor_id_fkey"),
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        Index("idx_asset_events_content", "content_id", text("created_at DESC")),
        Index("idx_asset_events_workspace", "workspace_id", text("created_at DESC")),
        Index(
            "idx_asset_events_workspace_type_created",
            "workspace_id",
            "event_type",
            text("created_at DESC"),
        ),
        {"comment": ("Append-only audit events for content assets "
                     "(created, versioned, ready, archived).")},
    )


__all__ = ["AssetEvent", "ContentChunk"]

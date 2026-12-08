"""Bi-temporal memory items.

A memory is a fact with a validity window, not a mutable row. When the user
changes their mind we close the old row (``valid_to`` + ``superseded_by``) and
insert a new one; nothing is overwritten in place.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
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
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base

_TSV_SQL = "to_tsvector('simple', coalesce(content_tokens, content))"


class MemoryItem(Base):
    __tablename__ = "memory_items"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('USER','WORKSPACE')", name="memory_items_scope_check"
        ),
        CheckConstraint(
            "kind IN ('FACT','PREFERENCE','DECISION','GOAL','ENTITY','RELATION')",
            name="memory_items_kind_check",
        ),
        CheckConstraint(
            "status IN ('CANDIDATE','ACTIVE','ARCHIVED','DELETED')",
            name="memory_items_status_check",
        ),
        CheckConstraint(
            "importance BETWEEN 1 AND 5", name="memory_items_importance_check"
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="memory_items_confidence_check",
        ),
        Index("memory_items_hash", "workspace_id", "scope", "user_id", "content_hash"),
        Index(
            "memory_items_scope",
            "workspace_id",
            "scope",
            "user_id",
            "status",
            text("importance DESC"),
        ),
        Index("memory_items_tsv", "tsv", postgresql_using="gin"),
        Index(
            "memory_items_vec",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_where=text("status = 'ACTIVE' AND embedding IS NOT NULL"),
        ),
        {"comment": "Bi-temporal memory facts with provenance and validity windows."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="memory_items_workspace_id_fkey"),
        nullable=False,
    )
    user_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL", name="memory_items_user_id_fkey")
    )
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    #: jieba 分词结果，供生成的 tsv 使用；与 knowledge_chunks 同一口径。
    content_tokens: Mapped[str | None] = mapped_column(Text)
    tsv: Mapped[str | None] = mapped_column(
        TSVECTOR, Computed(_TSV_SQL, persisted=True)
    )
    entities: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    valid_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "memory_items.id",
            ondelete="SET NULL",
            name="memory_items_superseded_by_fkey",
        ),
    )
    confidence: Mapped[float] = mapped_column(
        Numeric(3, 2), nullable=False, server_default=text("0.70")
    )
    importance: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    source_event_ids: Mapped[list[UUID]] = mapped_column(
        ARRAY(Uuid), nullable=False, server_default=text("'{}'::uuid[]")
    )
    source_entity_refs: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1024))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CANDIDATE'"))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


__all__ = ["MemoryItem"]

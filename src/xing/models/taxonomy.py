"""内容组织：标签体系、资产-标签关系、集合。

标签维度是受控的，不是自由 tag 堆：
- TOPIC / AUDIENCE / FUNNEL / GENRE / CHANNEL / SENSITIVITY
每个维度有独立词表，资产通过 content_asset_tags 多对多关联。

集合是资产的容器：系列、项目、客户、主题。与标签分开：
- 集合回答「这组内容属于哪个项目」
- 标签回答「这条内容是什么属性」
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
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base


class ContentCollection(Base):
    __tablename__ = "content_collections"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="content_collections_workspace_id_fkey",
        ),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    #: SERIES / PROJECT / CLIENT / TOPIC
    kind: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'SERIES'")
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'ACTIVE'")
    )
    visibility: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'WORKSPACE'")
    )
    created_by: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "users.id", ondelete="RESTRICT", name="content_collections_created_by_fkey"
        ),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "name", name="content_collections_workspace_name_key"
        ),
        CheckConstraint(
            "kind IN ('SERIES','PROJECT','CLIENT','TOPIC')",
            name="content_collections_kind_check",
        ),
        CheckConstraint(
            "status IN ('ACTIVE','ARCHIVED')",
            name="content_collections_status_check",
        ),
        CheckConstraint(
            "visibility IN ('PRIVATE','WORKSPACE','SHARED')",
            name="content_collections_visibility_check",
        ),
        Index("idx_content_collections_workspace", "workspace_id", "status"),
        {"comment": "Named containers for assets: series, project, client, topic."},
    )


class ContentCollectionItem(Base):
    """Many-to-many membership between collections and assets.

    ``contents.collection_id`` remains the legacy/default collection. The
    membership table is additive so one asset can belong to multiple projects
    without changing the old one-collection API contract.
    """

    __tablename__ = "content_collection_items"
    __table_args__ = (
        UniqueConstraint(
            "collection_id",
            "content_id",
            name="content_collection_items_collection_content_key",
        ),
        Index("idx_content_collection_items_collection", "collection_id", "content_id"),
        Index("idx_content_collection_items_content", "content_id"),
        {"comment": "Additive collection membership; one asset can join many collections."},
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="content_collection_items_workspace_id_fkey",
        ),
        nullable=False,
    )
    collection_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "content_collections.id",
            ondelete="CASCADE",
            name="content_collection_items_collection_id_fkey",
        ),
        nullable=False,
    )
    content_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "contents.id",
            ondelete="CASCADE",
            name="content_collection_items_content_id_fkey",
        ),
        nullable=False,
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ContentTag(Base):
    __tablename__ = "content_tags"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="content_tags_workspace_id_fkey",
        ),
        nullable=False,
    )
    dimension: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    parent_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "content_tags.id",
            ondelete="SET NULL",
            name="content_tags_parent_id_fkey",
        ),
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'ACTIVE'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "dimension", "name", name="content_tags_workspace_dimension_name_key"
        ),
        CheckConstraint(
            "dimension IN ('TOPIC','AUDIENCE','FUNNEL','GENRE','CHANNEL','SENSITIVITY')",
            name="content_tags_dimension_check",
        ),
        CheckConstraint(
            "status IN ('ACTIVE','ARCHIVED')",
            name="content_tags_status_check",
        ),
        Index("idx_content_tags_workspace_dimension", "workspace_id", "dimension", "status"),
        {"comment": "Controlled vocabulary. One row per dimension value."},
    )


class ContentAssetTag(Base):
    __tablename__ = "content_asset_tags"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="content_asset_tags_workspace_id_fkey",
        ),
        nullable=False,
    )
    content_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "contents.id",
            ondelete="CASCADE",
            name="content_asset_tags_content_id_fkey",
        ),
        nullable=False,
    )
    tag_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "content_tags.id",
            ondelete="CASCADE",
            name="content_asset_tags_tag_id_fkey",
        ),
        nullable=False,
    )
    confidence: Mapped[Decimal] = mapped_column(
        Numeric(4, 3), nullable=False, server_default=text("1.0")
    )
    #: AI / HUMAN
    source: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'HUMAN'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        UniqueConstraint(
            "content_id", "tag_id", name="content_asset_tags_content_tag_key"
        ),
        CheckConstraint(
            "source IN ('AI','HUMAN')", name="content_asset_tags_source_check"
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="content_asset_tags_confidence_check",
        ),
        Index("idx_content_asset_tags_content", "content_id"),
        Index("idx_content_asset_tags_tag", "workspace_id", "tag_id"),
        {"comment": "Multi-label relation between assets and controlled tags."},
    )


class TagDimension:
    TOPIC = "TOPIC"
    AUDIENCE = "AUDIENCE"
    FUNNEL = "FUNNEL"
    GENRE = "GENRE"
    CHANNEL = "CHANNEL"
    SENSITIVITY = "SENSITIVITY"


class CollectionKind:
    SERIES = "SERIES"
    PROJECT = "PROJECT"
    CLIENT = "CLIENT"
    TOPIC = "TOPIC"


__all__ = [
    "CollectionKind",
    "ContentAssetTag",
    "ContentCollection",
    "ContentTag",
    "TagDimension",
]

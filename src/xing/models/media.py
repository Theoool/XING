"""配图素材库与配图槽位。

三个对象：

- ``media_assets``：本地素材库。所有来源（上传 / Pexels / Tavily / AI）
  最终都落到这一张表，图片字节在 MinIO，DB 只存 key 与元数据。
- ``illustration_slots``：成稿里「这里需要一张什么图」，内文槽位锚定到
  ``content_version_id + segment_index + segment_hash``。
- ``illustration_candidates``：某个槽位的候选图，引用素材库。

配图不写进 ``content_versions.body``：正文版本保持不可变，图片作为附着物，
导出时按锚点渲染。这样改稿不会把图片位置改乱，也不会让版本 diff 里出现
二进制噪声。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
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
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from xing.db.base import Base

_TSV_SQL = "to_tsvector('simple', coalesce(caption_tokens, caption, ''))"


class MediaAsset(Base):
    """本地素材库的一张图。"""

    __tablename__ = "media_assets"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("workspaces.id", ondelete="CASCADE", name="media_assets_workspace_id_fkey"),
        nullable=False,
    )

    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'IMAGE'"))
    #: pexels / tavily / upload / ai
    provider: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'upload'"))
    #: Pexels photo id 等外部标识，用于去重与回查。
    external_id: Mapped[str | None] = mapped_column(Text)

    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    thumb_key: Mapped[str | None] = mapped_column(Text)
    mime: Mapped[str] = mapped_column(Text, nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    phash: Mapped[str | None] = mapped_column(Text)

    #: UPLOAD / WEB / AI / IMPORT
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    #: 原始直链只作溯源，前端不直接加载；展示走本地 MinIO 预签名 URL。
    source_url: Mapped[str | None] = mapped_column(Text)
    source_page_url: Mapped[str | None] = mapped_column(Text)
    source_domain: Mapped[str | None] = mapped_column(Text)
    source_title: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(Text)

    #: OWNED / PUBLIC_DOMAIN / CC0 / CC_BY / CC_BY_SA / LICENSE_FREE /
    #: EDITORIAL_USE / UNKNOWN / ALL_RIGHTS_RESERVED
    license_type: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'UNKNOWN'")
    )
    license_url: Mapped[str | None] = mapped_column(Text)
    attribution_text: Mapped[str | None] = mapped_column(Text)

    caption: Mapped[str | None] = mapped_column(Text)
    #: 应用侧 jieba 分词，空格连接；中文不能直接依赖 Postgres 默认分词。
    caption_tokens: Mapped[str | None] = mapped_column(Text)
    alt_text: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    caption_embedding: Mapped[list[float] | None] = mapped_column(Vector(1024))
    caption_tsv: Mapped[str | None] = mapped_column(
        TSVECTOR, Computed(_TSV_SQL, persisted=True)
    )

    ai_generated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    #: UNKNOWN / PASS / REVIEW / BLOCK
    safety_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'UNKNOWN'")
    )
    text_in_image: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    watermark: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    vision_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    vision_model: Mapped[str | None] = mapped_column(Text)
    #: 最近一次视觉复核的原始结构化结果（caption/scene/matches_brief/safety…）。
    vision: Mapped[dict[str, object] | None] = mapped_column(JSONB)

    created_by: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL", name="media_assets_created_by_fkey")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("kind IN ('IMAGE')", name="media_assets_kind_check"),
        CheckConstraint(
            "source_type IN ('UPLOAD','WEB','AI','IMPORT')",
            name="media_assets_source_check",
        ),
        CheckConstraint(
            "license_type IN ('OWNED','PUBLIC_DOMAIN','CC0','CC_BY','CC_BY_SA',"
            "'LICENSE_FREE','EDITORIAL_USE','UNKNOWN','ALL_RIGHTS_RESERVED')",
            name="media_assets_license_check",
        ),
        CheckConstraint(
            "safety_status IN ('UNKNOWN','PASS','REVIEW','BLOCK')",
            name="media_assets_safety_check",
        ),
        Index(
            "media_assets_sha",
            "workspace_id",
            "sha256",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("media_assets_tags", "tags", postgresql_using="gin"),
        Index("media_assets_caption_tsv", "caption_tsv", postgresql_using="gin"),
        Index(
            "media_assets_embedding",
            "caption_embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"caption_embedding": "vector_cosine_ops"},
        ),
        Index("media_assets_provider_external", "provider", "external_id"),
        Index("media_assets_workspace_created", "workspace_id", text("created_at DESC")),
    )


class IllustrationSlot(Base):
    """成稿里的一个配图位置。"""

    __tablename__ = "illustration_slots"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id",
            ondelete="CASCADE",
            name="illustration_slots_workspace_id_fkey",
        ),
        nullable=False,
    )
    content_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("contents.id", ondelete="CASCADE", name="illustration_slots_content_id_fkey"),
        nullable=False,
    )
    content_version_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "content_versions.id",
            ondelete="CASCADE",
            name="illustration_slots_content_version_id_fkey",
        ),
        nullable=False,
    )
    plan_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)

    slot_key: Mapped[str] = mapped_column(Text, nullable=False)
    #: COVER / INLINE
    role: Mapped[str] = mapped_column(Text, nullable=False)
    anchor_segment_index: Mapped[int | None] = mapped_column(Integer)
    anchor_segment_hash: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    #: 搜图/视觉复核用的单主体描述。
    search_brief: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("''")
    )
    #: AI 生图用的完整理想画面。
    visual_brief: Mapped[str] = mapped_column(Text, nullable=False)
    search_queries: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: AUTO / LIBRARY_ONLY / WEB_ONLY / NO_AI / AI_ONLY
    source_preference: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'AUTO'")
    )
    style_key: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'editorial_film'")
    )
    aspect_ratio: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'16:9'")
    )

    #: PLANNED / RUNNING / CANDIDATES_READY / SELECTED / STALE / SKIPPED / FAILED
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'PLANNED'"))
    #: 不设 FK：candidate 表引用 slot，slot 再引用 candidate 会形成循环。
    #: 服务层校验候选属于本槽位。
    selected_candidate_id: Mapped[UUID | None] = mapped_column(Uuid)

    created_by: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="SET NULL", name="illustration_slots_created_by_fkey"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint("role IN ('COVER','INLINE')", name="illustration_slots_role_check"),
        CheckConstraint(
            "status IN ('PLANNED','RUNNING','CANDIDATES_READY','SELECTED',"
            "'STALE','SKIPPED','FAILED')",
            name="illustration_slots_status_check",
        ),
        CheckConstraint(
            "(role = 'COVER' AND anchor_segment_index IS NULL AND anchor_segment_hash IS NULL) "
            "OR (role = 'INLINE' AND anchor_segment_index IS NOT NULL "
            "AND anchor_segment_hash IS NOT NULL)",
            name="illustration_slots_anchor_check",
        ),
        UniqueConstraint(
            "content_id",
            "content_version_id",
            "plan_id",
            "slot_key",
            name="illustration_slots_plan_key",
        ),
        Index("illustration_slots_content_status", "content_id", "status"),
        Index("illustration_slots_version_order", "content_version_id", "sort_order"),
    )


class IllustrationCandidate(Base):
    """一个槽位的候选图。"""

    __tablename__ = "illustration_candidates"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "workspaces.id", ondelete="CASCADE", name="illustration_candidates_workspace_id_fkey"
        ),
        nullable=False,
    )
    slot_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "illustration_slots.id",
            ondelete="CASCADE",
            name="illustration_candidates_slot_id_fkey",
        ),
        nullable=False,
    )
    media_asset_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "media_assets.id",
            ondelete="CASCADE",
            name="illustration_candidates_media_asset_id_fkey",
        ),
        nullable=False,
    )

    #: LIBRARY / WEB / AI
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[Decimal] = mapped_column(
        Numeric(5, 4), nullable=False, server_default=text("0")
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    #: CANDIDATE / SELECTED / REJECTED / FAILED
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CANDIDATE'"))
    agent_step: Mapped[int | None] = mapped_column(Integer)
    vision_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    vision_reason: Mapped[str | None] = mapped_column(Text)
    vision_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "source_type IN ('LIBRARY','WEB','AI')",
            name="illustration_candidates_source_check",
        ),
        CheckConstraint(
            "status IN ('CANDIDATE','SELECTED','REJECTED','FAILED')",
            name="illustration_candidates_status_check",
        ),
        UniqueConstraint(
            "slot_id", "media_asset_id", name="illustration_candidates_slot_asset_key"
        ),
        Index("illustration_candidates_slot_rank", "slot_id", "status", "rank"),
    )


__all__ = ["IllustrationCandidate", "IllustrationSlot", "MediaAsset"]

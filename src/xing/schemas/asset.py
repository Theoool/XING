"""内容资产 API 契约。

资产 = 扩展后的 ``contents``。正文修改仍然走「新增版本」，
所以这里不提供 PATCH body；PATCH 只改标题/摘要/类型/可见性等元数据。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from xing.schemas.brief import BriefDoc
from xing.schemas.content import ContentVersionOut

AssetType = Literal[
    "ARTICLE",
    "POST",
    "SCRIPT",
    "AUDIO",
    "NOTE",
    "SUMMARY",
    "BRIEF",
    "TEMPLATE",
    "FAQ",
    "VARIANT",
]
AssetKind = Literal["SOURCE", "DERIVED", "COMPOSED"]
AssetSourceType = Literal["UPLOAD", "URL", "PASTE", "GENERATED", "CHAT", "IMPORT"]
AssetVisibility = Literal["PRIVATE", "WORKSPACE", "SHARED"]


class AssetCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body: str | None = None
    asset_type: AssetType = "ARTICLE"
    asset_kind: AssetKind = "COMPOSED"
    summary: str | None = Field(default=None, max_length=2000)
    source_type: AssetSourceType = "GENERATED"
    source_ref: str | None = Field(default=None, max_length=2000)
    parent_asset_id: UUID | None = None
    collection_id: UUID | None = None
    visibility: AssetVisibility = "WORKSPACE"
    language: str = Field(default="zh", min_length=2, max_length=16)


class AssetImport(BaseModel):
    """文本导入。P0 先支持粘贴文本；文件/URL 复用同一服务后再接。"""

    title: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1, max_length=2_000_000)
    asset_type: AssetType = "NOTE"
    asset_kind: AssetKind = "SOURCE"
    summary: str | None = Field(default=None, max_length=2000)
    source_type: AssetSourceType = "PASTE"
    source_ref: str | None = Field(default=None, max_length=2000)
    parent_asset_id: UUID | None = None
    collection_id: UUID | None = None
    visibility: AssetVisibility = "WORKSPACE"
    language: str = Field(default="zh", min_length=2, max_length=16)


class AssetUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    summary: str | None = Field(default=None, max_length=2000)
    asset_type: AssetType | None = None
    asset_kind: AssetKind | None = None
    source_type: AssetSourceType | None = None
    source_ref: str | None = Field(default=None, max_length=2000)
    collection_id: UUID | None = None
    visibility: AssetVisibility | None = None
    language: str | None = Field(default=None, min_length=2, max_length=16)

    @model_validator(mode="after")
    def _reject_explicit_null(self) -> AssetUpdate:
        nullable = {"summary", "source_ref", "collection_id"}
        for name in self.model_fields_set:
            if name not in nullable and getattr(self, name) is None:
                raise ValueError(f"{name} 不能为 null")
        return self


class AssetReady(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class AssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    topic_id: UUID | None
    decision_id: UUID | None
    title: str
    asset_type: str
    asset_kind: str
    summary: str | None
    content_type: str
    status: str
    visibility: str
    language: str
    source_type: str
    source_ref: str | None
    parent_asset_id: UUID | None
    variant_group_id: UUID | None = None
    detached_at: datetime | None = None
    collection_id: UUID | None
    ready_at: datetime | None
    ready_by: UUID | None
    current_version_number: int
    lock_version: int
    created_at: datetime
    updated_at: datetime
    current_version: ContentVersionOut | None = None


class TrashedAssetOut(AssetOut):
    """回收站列表项。``days_left`` 为 0 时只等下一轮清理。"""

    deleted_at: datetime
    deleted_by: UUID | None
    expires_at: datetime
    days_left: int


class TrashEmptyOut(BaseModel):
    """清空回收站的结果。被下游产物引用的资产会跳过而不是让整批失败。"""

    purged: int
    skipped: int = 0
    in_use_ids: list[UUID] = Field(default_factory=list)


class AssetVariantCreate(BaseModel):
    """从母资产派生一个变体。body 为空时复制母资产当前版本。"""

    title: str | None = Field(default=None, min_length=1, max_length=300)
    asset_type: AssetType = "POST"
    body: str | None = None
    collection_id: UUID | None = None


class VariantGenerate(BaseModel):
    """Queue a Recipe-driven variant generation, rather than copying the body."""

    asset_type: AssetType = "POST"
    recipe_key: str = Field(default="variant.post", min_length=1, max_length=100)
    instruction: str | None = Field(default=None, max_length=2000)
    audience: str | None = Field(default=None, max_length=200)
    params: dict[str, Any] = Field(default_factory=dict)
    collection_id: UUID | None = None


class VariantGroupOut(BaseModel):
    root: AssetOut
    members: list[AssetOut] = Field(default_factory=list)


class FactCheckOut(BaseModel):
    asset_id: UUID
    version: int
    fact_check: dict[str, Any] | None


class AssetBriefUpdate(BaseModel):
    brief: BriefDoc
    change_summary: str = Field(min_length=1, max_length=300)


class AssetUrlImport(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    title: str | None = Field(default=None, max_length=300)
    summary: str | None = Field(default=None, max_length=2000)
    asset_type: AssetType = "ARTICLE"
    asset_kind: AssetKind = "SOURCE"
    parent_asset_id: UUID | None = None
    collection_id: UUID | None = None
    visibility: AssetVisibility = "WORKSPACE"
    language: str = Field(default="zh", min_length=2, max_length=16)


class AssetImportOut(BaseModel):
    asset: AssetOut
    chunks: int


__all__ = [
    "AssetCreate",
    "AssetImport",
    "AssetImportOut",
    "AssetUrlImport",
    "FactCheckOut",
    "VariantGenerate",
    "VariantGroupOut",
    "AssetBriefUpdate",
    "AssetVariantCreate",
    "AssetKind",
    "AssetOut",
    "AssetReady",
    "AssetSourceType",
    "AssetType",
    "AssetUpdate",
    "AssetVisibility",
    "TrashEmptyOut",
    "TrashedAssetOut",
]

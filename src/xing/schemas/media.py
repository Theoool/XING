"""素材库与配图的 API 契约。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

MediaSourceType = Literal["UPLOAD", "WEB", "AI", "IMPORT"]
LicenseType = Literal[
    "OWNED",
    "PUBLIC_DOMAIN",
    "CC0",
    "CC_BY",
    "CC_BY_SA",
    "LICENSE_FREE",
    "EDITORIAL_USE",
    "UNKNOWN",
    "ALL_RIGHTS_RESERVED",
]
SourcePreference = Literal["AUTO", "LIBRARY_ONLY", "WEB_ONLY", "NO_AI", "AI_ONLY"]


class MediaAssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    provider: str
    source_type: str
    source_domain: str | None = None
    source_page_url: str | None = None
    author: str | None = None
    license_type: str
    license_url: str | None = None
    attribution_text: str | None = None
    caption: str | None = None
    alt_text: str | None = None
    tags: list[str] = Field(default_factory=list)
    width: int
    height: int
    ai_generated: bool
    created_at: datetime
    #: 本地 MinIO 的预签名地址；不是远程源地址。
    url: str | None = None
    thumb_url: str | None = None


class MediaUploadPresignIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(default="image/jpeg", max_length=100)
    size_bytes: int = Field(gt=0, le=20 * 1024 * 1024)


class MediaUploadPresignOut(BaseModel):
    media_id: UUID
    storage_key: str
    upload_url: str
    expires_in: int


class MediaUploadCommitOut(BaseModel):
    asset: MediaAssetOut
    duplicate: bool = False


class IllustrationRunIn(BaseModel):
    version_number: int | None = Field(default=None, ge=1)
    max_inline: int = Field(default=3, ge=2, le=4)
    style_key: str = Field(default="editorial_film", max_length=60)
    source_preference: SourcePreference = "AUTO"
    auto_attach: bool = True
    force: bool = False


class IllustrationCandidateOut(BaseModel):
    id: UUID
    media_asset_id: UUID
    source_type: str
    score: float
    reason: str
    rank: int
    status: str
    vision_score: float | None = None
    vision_reason: str | None = None
    media: MediaAssetOut


class IllustrationSlotOut(BaseModel):
    id: UUID
    content_id: UUID
    content_version_id: UUID
    slot_key: str
    role: str
    anchor_segment_index: int | None = None
    anchor_segment_hash: str | None = None
    anchor_text: str | None = None
    purpose: str
    search_brief: str = ""
    visual_brief: str
    search_queries: list[str] = Field(default_factory=list)
    source_preference: str
    style_key: str
    aspect_ratio: str
    status: str
    selected_candidate_id: UUID | None = None
    candidates: list[IllustrationCandidateOut] = Field(default_factory=list)


class IllustrationListOut(BaseModel):
    content_id: UUID
    version_number: int
    version_id: UUID
    plan_id: UUID | None = None
    slots: list[IllustrationSlotOut] = Field(default_factory=list)


class IllustrationSlotPatch(BaseModel):
    purpose: str | None = Field(default=None, max_length=2000)
    search_brief: str | None = Field(default=None, max_length=300)
    visual_brief: str | None = Field(default=None, max_length=2000)
    search_queries: list[str] | None = None
    source_preference: SourcePreference | None = None
    aspect_ratio: str | None = Field(default=None, max_length=20)
    anchor_segment_index: int | None = None
    anchor_segment_hash: str | None = None
    status: Literal["SKIPPED", "PLANNED"] | None = None
    sort_order: int | None = None


class IllustrationSelectOut(BaseModel):
    slot_id: UUID
    candidate_id: UUID
    status: str


__all__ = [
    "IllustrationCandidateOut",
    "IllustrationListOut",
    "IllustrationRunIn",
    "IllustrationSelectOut",
    "IllustrationSlotOut",
    "IllustrationSlotPatch",
    "LicenseType",
    "MediaAssetOut",
    "MediaSourceType",
    "MediaUploadCommitOut",
    "MediaUploadPresignIn",
    "MediaUploadPresignOut",
    "SourcePreference",
]

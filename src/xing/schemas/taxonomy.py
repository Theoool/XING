"""P1 内容组织契约：标签、资产标签、集合。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

TagDimension = Literal["TOPIC", "AUDIENCE", "FUNNEL", "GENRE", "CHANNEL", "SENSITIVITY"]
CollectionKind = Literal["SERIES", "PROJECT", "CLIENT", "TOPIC"]


class TagCreate(BaseModel):
    dimension: TagDimension
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    parent_id: UUID | None = None


class TagUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)


class TagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dimension: str
    name: str
    description: str | None
    parent_id: UUID | None
    status: str
    created_at: datetime
    updated_at: datetime


class AssetTagOut(BaseModel):
    id: UUID
    dimension: str
    name: str
    description: str | None
    confidence: float
    source: str


class AssetTagsSet(BaseModel):
    tag_ids: list[UUID] = Field(default_factory=list, max_length=8)


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    kind: CollectionKind = "SERIES"
    visibility: Literal["PRIVATE", "WORKSPACE", "SHARED"] = "WORKSPACE"


class CollectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    kind: CollectionKind | None = None
    visibility: Literal["PRIVATE", "WORKSPACE", "SHARED"] | None = None


class CollectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str | None
    kind: str
    status: str
    visibility: str
    created_by: UUID
    created_at: datetime
    updated_at: datetime


__all__ = [
    "AssetTagOut",
    "AssetTagsSet",
    "CollectionCreate",
    "CollectionKind",
    "CollectionOut",
    "CollectionUpdate",
    "TagCreate",
    "TagDimension",
    "TagOut",
    "TagUpdate",
]

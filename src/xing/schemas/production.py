"""发布登记与表现快照的接口契约。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

AgeBucket = Literal["1H", "6H", "24H", "72H", "7D", "30D"]


class PublicationRegister(BaseModel):
    platform: str = Field(min_length=1, max_length=40)
    publish_url: str | None = Field(default=None, max_length=2048)
    external_post_id: str | None = Field(default=None, max_length=255)
    published_at: datetime | None = None


class PublicationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    content_id: UUID
    production_id: UUID
    platform: str
    status: str
    publish_url: str | None = None
    external_post_id: str | None = None
    published_at: datetime | None = None
    created_at: datetime


class MetricsRecord(BaseModel):
    age_bucket: AgeBucket
    views: int = Field(default=0, ge=0)
    likes: int = Field(default=0, ge=0)
    comments: int = Field(default=0, ge=0)
    shares: int = Field(default=0, ge=0)
    saves: int = Field(default=0, ge=0)
    followers_gained: int = 0
    watch_time_ms: int = Field(default=0, ge=0)
    completion_rate: float | None = Field(default=None, ge=0, le=1)
    raw_metrics: dict = Field(default_factory=dict)


class PerformanceSnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    publication_id: UUID
    age_bucket: AgeBucket
    captured_at: datetime
    views: int
    likes: int
    comments: int
    shares: int
    saves: int
    followers_gained: int
    watch_time_ms: int
    completion_rate: float | None = None
    engagement_rate: float | None = None


__all__ = [
    "AgeBucket",
    "MetricsRecord",
    "PerformanceSnapshotOut",
    "PublicationOut",
    "PublicationRegister",
]

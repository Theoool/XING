"""Daily digest response models."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DigestHighlightOut(BaseModel):
    event_id: UUID | None = None
    source: str
    importance: int
    text: str


class DigestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    digest_date: date
    period: str = "DAY"
    timezone: str
    summary_md: str
    highlights: list[DigestHighlightOut] = Field(default_factory=list)
    open_loops: list[str] = Field(default_factory=list)
    event_count: int
    status: str
    model: str | None = None
    cost: float = 0.0
    created_at: datetime


class DigestRebuildIn(BaseModel):
    day: date | None = None
    timezone: str = Field(default="Asia/Shanghai", max_length=64)


__all__ = ["DigestHighlightOut", "DigestOut", "DigestRebuildIn"]

"""Memory API contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

MemoryScope = Literal["USER", "WORKSPACE"]
MemoryKind = Literal["FACT", "PREFERENCE", "DECISION", "GOAL", "ENTITY", "RELATION"]


class MemoryCreate(BaseModel):
    scope: MemoryScope = "USER"
    kind: MemoryKind = "FACT"
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=8000)
    entities: list[Any] = Field(default_factory=list)
    importance: int = Field(default=3, ge=1, le=5)
    confidence: float = Field(default=0.8, ge=0, le=1)
    source_event_ids: list[UUID] = Field(default_factory=list)


class MemoryUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=8000)
    importance: int | None = Field(default=None, ge=1, le=5)
    confidence: float | None = Field(default=None, ge=0, le=1)


class MemoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    scope: str
    kind: str
    title: str
    content: str
    entities: list[Any] = Field(default_factory=list)
    valid_from: datetime
    valid_to: datetime | None = None
    superseded_by: UUID | None = None
    confidence: float
    importance: int
    source_event_ids: list[UUID] = Field(default_factory=list)
    status: str
    use_count: int
    last_used_at: datetime | None = None
    created_at: datetime


class MemorySearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    kinds: list[MemoryKind] = Field(default_factory=list)
    scope: MemoryScope | None = None
    limit: int = Field(default=8, ge=1, le=30)


class MemoryHit(BaseModel):
    memory: MemoryOut
    score: float
    match_path: str


class MemoryFeedbackIn(BaseModel):
    useful: bool


__all__ = [
    "MemoryCreate",
    "MemoryFeedbackIn",
    "MemoryHit",
    "MemoryKind",
    "MemoryOut",
    "MemoryScope",
    "MemorySearchIn",
    "MemoryUpdate",
]

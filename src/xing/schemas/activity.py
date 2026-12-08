"""Activity timeline and "today" response models."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source: str
    event_type: str
    importance: int
    occurred_at: datetime
    actor_id: UUID | None = None
    entity_type: str | None = None
    entity_id: UUID | None = None
    task_id: UUID | None = None
    agent_run_id: UUID | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class OpenTaskOut(BaseModel):
    id: UUID
    task_type: str
    status: str
    created_at: datetime
    error: dict[str, Any] | None = None


class OpenApprovalOut(BaseModel):
    id: UUID
    content_id: UUID
    stage: str
    created_at: datetime


class TodayOut(BaseModel):
    day: date
    timezone: str
    event_count: int
    by_source: dict[str, int]
    highlights: list[ActivityOut]
    open_tasks: list[OpenTaskOut]
    pending_approvals: list[OpenApprovalOut]


__all__ = [
    "ActivityOut",
    "OpenApprovalOut",
    "OpenTaskOut",
    "TodayOut",
]

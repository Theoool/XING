"""编辑流程的请求/响应形状。"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class EditorialRunCreate(BaseModel):
    topic_id: UUID | None = None
    content_id: UUID | None = None


class GateFindingOut(BaseModel):
    code: str
    severity: str
    detail: str


class GateOut(BaseModel):
    name: str
    passed: bool
    blocking: bool
    repairable: bool
    summary: str
    findings: list[GateFindingOut] = Field(default_factory=list)


class RunTaskOut(BaseModel):
    id: UUID
    task_type: str
    status: str


class EditorialRunOut(BaseModel):
    id: UUID
    origin: str
    stage: str
    stage_label: str
    status: str
    attempt: int
    max_rounds: int
    topic_id: UUID | None = None
    content_id: UUID | None = None
    next_action: str
    next_action_label: str
    reason: str
    gate: GateOut | None = None
    tasks: list[RunTaskOut] = Field(default_factory=list)
    cost_total: float
    updated_at: datetime


class EditorialAdvanceOut(BaseModel):
    run: EditorialRunOut
    action: str
    task_id: UUID | None = None

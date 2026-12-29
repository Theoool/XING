"""编辑流程的请求/响应形状。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class EditorialRunCreate(BaseModel):
    topic_id: UUID | None = None
    content_id: UUID | None = None
    #: 用户定义的文章最大限度（字符数）。为空时按内容类型默认档位。
    max_chars: int | None = Field(default=None, ge=200, le=50000)
    #: 写成什么体裁（ARTICLE / VIDEO_SCRIPT / POST / AUDIO / DIALOGUE / OTHER）。为空按 ARTICLE。
    content_type: (
        Literal["ARTICLE", "VIDEO_SCRIPT", "AUDIO", "POST", "DIALOGUE", "OTHER"] | None
    ) = None


class EditorChoice(BaseModel):
    """Managing Editor 的一次受限判断：只从调用方允许的动作里选一个。"""

    action: str = Field(description="选择的下一个动作（必须在允许列表里）")
    reason: str = Field(default="", description="一句中文理由，不超过 60 字")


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
    max_chars: int | None = None
    content_type: str | None = None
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

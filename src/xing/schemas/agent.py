"""Agent conversation contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from xing.schemas.conversation import MessageOut


class AgentConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class AgentMessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=8000)
    #: read = 只读感知；act = 允许写工具投递任务。
    mode: Literal["read", "act"] = "read"


class AgentSendOut(BaseModel):
    user_message: MessageOut
    assistant_message: MessageOut
    run_id: UUID | None = None
    intent: str
    steps: int
    citations: list[dict[str, str]] = Field(default_factory=list)


class AgentRunOut(BaseModel):
    id: UUID
    status: str
    goal: str
    plan: dict[str, Any] | None = None
    output: dict[str, Any] | None = None
    step_count: int
    max_steps: int
    total_cost: float
    started_at: datetime
    completed_at: datetime | None = None


__all__ = [
    "AgentConversationCreate",
    "AgentMessageCreate",
    "AgentRunOut",
    "AgentSendOut",
]

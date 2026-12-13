"""Agent conversation contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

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


AgentNoteKind = Literal["FACT", "DECISION", "REJECTED", "GAP", "INSTRUCTION"]


class AgentRunNoteCreate(BaseModel):
    """人写一条 run 底稿。``GAP`` 也可以由工具自动写，但接口不禁止人补。"""

    kind: AgentNoteKind
    content: str = Field(min_length=1, max_length=4000)
    ref_id: UUID | None = None
    pinned: bool = False


class AgentInterruptCreate(BaseModel):
    """中途插一句话。它落成 pinned INSTRUCTION，下一次决策就会读到。"""

    instruction: str = Field(min_length=1, max_length=4000)


class AgentRunNoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    kind: AgentNoteKind
    content: str
    ref_id: UUID | None = None
    pinned: bool
    created_by: UUID | None = None
    created_at: datetime


__all__ = [
    "AgentConversationCreate",
    "AgentInterruptCreate",
    "AgentMessageCreate",
    "AgentNoteKind",
    "AgentRunNoteCreate",
    "AgentRunNoteOut",
    "AgentRunOut",
    "AgentSendOut",
]

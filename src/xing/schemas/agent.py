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


class AgentResumeCreate(BaseModel):
    """人对一次挂起的写操作做裁决。批准则继续执行，拒绝则跳过并说明。"""

    approved: bool = Field(description="是否批准被挂起的写工具调用")


class AgentResumeOut(BaseModel):
    """恢复一次挂起执行的结果。``PENDING`` = 又停在了下一个审批点。"""

    run_id: UUID
    approved: bool
    status: Literal["COMPLETED", "PENDING"]
    answer: str | None = None
    citations: list[dict[str, str]] = Field(default_factory=list)
    #: ``PENDING`` 时的下一个审批载荷（``{run_id, calls, question}``），前端接着画审批卡。
    pending: dict[str, Any] | None = None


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
    "AgentResumeCreate",
    "AgentResumeOut",
    "AgentMessageCreate",
    "AgentNoteKind",
    "AgentRunNoteCreate",
    "AgentRunNoteOut",
    "AgentRunOut",
    "AgentSendOut",
]

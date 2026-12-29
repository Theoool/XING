"""工作流交互的统一读模型与动作契约。

这里不新增业务表：``WorkflowSnapshot`` 只是把 tasks / topics /
editorial_runs / contents / approvals 等真实事实投影成前端可以连续阅读的
一条工作流。所有状态都从业务表派生，避免出现第二个真相。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from xing.schemas.trace import TaskTrace

WorkflowStepStatus = Literal[
    "PENDING",
    "WAITING",
    "RUNNING",
    "RETRYING",
    "DONE",
    "FAILED",
    "CANCELLED",
    "SKIPPED",
]

WorkflowStatus = Literal[
    "RUNNING",
    "WAITING_HUMAN",
    "DONE",
    "FAILED",
    "CANCELLED",
    "REJECTED",
]

WorkflowKind = Literal["DISCOVERY", "PRODUCTION", "LEGACY_TOPIC"]

WorkflowActionId = Literal[
    "select_topic",
    "reject_topic",
    "approve",
    "request_revision",
    "retry_stage",
    "cancel",
    "restart",
]


class WorkflowStep(BaseModel):
    key: str
    label: str
    status: WorkflowStepStatus
    summary: str
    task_id: UUID | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: int | None = None
    cost: float | None = None
    retryable: bool = False
    inspectable: bool = False
    attempt: int | None = None
    error: dict[str, Any] | None = None


class WorkflowCandidate(BaseModel):
    id: UUID
    title: str
    status: str
    angle: str | None = None
    audience: str | None = None
    thesis: str | None = None
    verdict: str | None = None
    reason: str | None = None
    trend_score: float | None = None
    relevance_score: float | None = None
    potential_score: float | None = None
    recommended: bool = False
    stance_count: int = 0
    evidence_count: int = 0
    can_select: bool = False
    blocked_reason: str | None = None
    blocked_detail: str | None = None
    gaps: list[str] = Field(default_factory=list)


class WorkflowAction(BaseModel):
    id: WorkflowActionId
    label: str
    kind: Literal["primary", "secondary", "danger"] = "secondary"
    requires_input: list[str] = Field(default_factory=list)


class WorkflowGate(BaseModel):
    type: Literal["TOPIC_SELECTION", "HUMAN_REVIEW", "ATTENTION_REQUIRED"]
    title: str
    description: str
    blocking_reason: str | None = None
    actions: list[WorkflowAction] = Field(default_factory=list)


class WorkflowProgress(BaseModel):
    done: int = 0
    total: int = 0
    percent: int = 0


class WorkflowArtifacts(BaseModel):
    candidates: list[WorkflowCandidate] = Field(default_factory=list)
    topic_id: UUID | None = None
    content_id: UUID | None = None
    editorial_run_id: UUID | None = None
    next_workflow_id: str | None = None
    #: 这条作品的体裁（ARTICLE / VIDEO_SCRIPT / POST / AUDIO / DIALOGUE / OTHER），来自 run.state。
    content_type: str | None = None


class WorkflowSnapshot(BaseModel):
    workflow_id: str
    kind: WorkflowKind
    title: str
    status: WorkflowStatus
    phase: str
    summary: str
    progress: WorkflowProgress = Field(default_factory=WorkflowProgress)
    steps: list[WorkflowStep] = Field(default_factory=list)
    gate: WorkflowGate | None = None
    allowed_actions: list[WorkflowAction] = Field(default_factory=list)
    artifacts: WorkflowArtifacts = Field(default_factory=WorkflowArtifacts)
    cost_total: float | None = None
    started_at: datetime
    updated_at: datetime


class WorkflowCreate(BaseModel):
    seed_type: Literal["event", "direction"]
    event_id: UUID | None = None
    direction: str | None = Field(default=None, max_length=2000)
    count: int | None = Field(default=None, ge=3, le=8)

    @model_validator(mode="after")
    def _validate_seed(self) -> WorkflowCreate:
        if self.seed_type == "event" and self.event_id is None:
            raise ValueError("seed_type=event 需要 event_id")
        if self.seed_type == "direction" and not (self.direction or "").strip():
            raise ValueError("seed_type=direction 需要 direction")
        return self


class WorkflowActionRequest(BaseModel):
    action: WorkflowActionId
    topic_id: UUID | None = None
    rationale: str | None = Field(default=None, max_length=2000)
    comment: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=1000)
    step: str | None = Field(default=None, max_length=40)
    max_chars: int | None = Field(default=None, ge=200, le=50000)
    #: 选定后新建 editorial run 的体裁（可选，空则按 ARTICLE）。
    content_type: (
        Literal["ARTICLE", "VIDEO_SCRIPT", "AUDIO", "POST", "DIALOGUE", "OTHER"] | None
    ) = None


class WorkflowActionOut(BaseModel):
    workflow_id: str
    snapshot: WorkflowSnapshot
    redirect_workflow_id: str | None = None
    message: str | None = None


class WorkflowStepDetail(BaseModel):
    workflow_id: str
    step: WorkflowStep
    summary: str
    result: dict[str, Any] = Field(default_factory=dict)
    checks: dict[str, Any] = Field(default_factory=dict)
    context: dict[str, Any] | None = None
    trace: TaskTrace | None = None
    decision: dict[str, Any] | None = None
    approval: dict[str, Any] | None = None


__all__ = [
    "WorkflowAction",
    "WorkflowActionId",
    "WorkflowActionOut",
    "WorkflowActionRequest",
    "WorkflowArtifacts",
    "WorkflowCandidate",
    "WorkflowCreate",
    "WorkflowGate",
    "WorkflowKind",
    "WorkflowProgress",
    "WorkflowSnapshot",
    "WorkflowStatus",
    "WorkflowStep",
    "WorkflowStepDetail",
    "WorkflowStepStatus",
]

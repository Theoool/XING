"""Cohesive slice of workflow_service: common."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.authz import Perm, has_permission
from xing.core.errors import ApiError
from xing.models.runtime import AgentRun
from xing.models.task import Task, TaskStatus
from xing.schemas.workflow import (
    WorkflowAction,
    WorkflowActionId,
    WorkflowProgress,
    WorkflowSnapshot,
    WorkflowStep,
)

_TERMINAL = ("DONE", "FAILED", "CANCELLED", "REJECTED")
_TASK_TO_STEP: dict[str, str] = {
    TaskStatus.PENDING: "PENDING",
    TaskStatus.READY: "WAITING",
    TaskStatus.WAITING: "WAITING",
    TaskStatus.RUNNING: "RUNNING",
    TaskStatus.RETRYING: "RETRYING",
    TaskStatus.SUCCEEDED: "DONE",
    TaskStatus.FAILED: "FAILED",
    TaskStatus.CANCELLED: "CANCELLED",
}
_STEP_LABELS: dict[str, str] = {
    "expand": "展开候选",
    "opinion": "舆论检测",
    "score": "选题评分",
    "select": "选定选题",
    "research": "研究取证",
    "draft": "写作",
    "review": "评审",
    "human": "人工终审",
}
_ACTION_PERMISSIONS: dict[WorkflowActionId, Perm] = {
    "select_topic": Perm.TOPIC_WRITE,
    "reject_topic": Perm.TOPIC_WRITE,
    "approve": Perm.CONTENT_APPROVE,
    "request_revision": Perm.CONTENT_APPROVE,
    "retry_stage": Perm.CONTENT_WRITE,
    "cancel": Perm.CONTENT_WRITE,
    "restart": Perm.CONTENT_WRITE,
}
_STAGE_TASK_TYPE: dict[str, str] = {
    "research": "deepen_topic",
    "draft": "write_content",
    "review": "review_content",
    "revise": "rewrite_content",
}


def parse_ref(workflow_ref: str) -> tuple[str, UUID]:
    """把外部 workflow_ref（seed_/work_/topic_ + UUID）解析成类型与 id。"""
    for prefix in ("seed_", "work_", "topic_"):
        if workflow_ref.startswith(prefix):
            raw = workflow_ref[len(prefix) :]
            try:
                return prefix[:-1], UUID(raw)
            except ValueError:
                break
    raise ApiError(404, "WORKFLOW_NOT_FOUND", "工作流不存在")


def make_ref(kind: str, entity_id: UUID) -> str:
    return f"{kind}_{entity_id}"


def _require_permission(role: str, permission: Perm) -> None:
    if not has_permission(role, permission):
        raise ApiError(
            403,
            "FORBIDDEN",
            f"当前角色（{role}）没有这个操作的权限",
            details={"permission": str(permission), "role": role},
        )


def _action(
    action_id: WorkflowActionId,
    label: str,
    kind: str = "secondary",
    requires_input: Sequence[str] = (),
) -> WorkflowAction:
    return WorkflowAction(
        id=action_id,
        label=label,
        kind=kind,  # type: ignore[arg-type]
        requires_input=list(requires_input),
    )


def _allowed_actions(actions: Iterable[WorkflowAction], role: str) -> list[WorkflowAction]:
    return [item for item in actions if has_permission(role, _ACTION_PERMISSIONS[item.id])]


def _duration_ms(task: Task) -> int | None:
    """只给已完成任务返回耗时；进行中的耗时由前端本地计时，避免快照每秒抖动。"""
    if task.started_at is None or task.completed_at is None:
        return None
    return max(0, int((task.completed_at - task.started_at).total_seconds() * 1000))


def _task_error(task: Task) -> dict[str, Any] | None:
    if not isinstance(task.error, dict) or not task.error:
        return None
    return dict(task.error)


def _error_message(task: Task) -> str:
    error = _task_error(task) or {}
    for key in ("message", "reason", "detail", "code"):
        value = error.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "任务失败"


async def _task_cost_map(
    session: AsyncSession, *, workspace_id: UUID, task_ids: Sequence[UUID]
) -> dict[UUID, float]:
    if not task_ids:
        return {}
    rows = (
        await session.execute(
            select(
                AgentRun.task_id,
                func.coalesce(func.sum(AgentRun.total_cost), 0),
            )
            .where(
                AgentRun.workspace_id == workspace_id,
                AgentRun.task_id.in_(list(task_ids)),
            )
            .group_by(AgentRun.task_id)
        )
    ).all()
    return {task_id: round(float(total or 0), 4) for task_id, total in rows if task_id is not None}


def _task_step(
    key: str,
    task: Task | None,
    *,
    summary: str | None = None,
    cost_map: dict[UUID, float] | None = None,
    retryable: bool = True,
    inspectable: bool = True,
    attempt: int | None = None,
    status_override: str | None = None,
) -> WorkflowStep:
    label = _STEP_LABELS[key]
    if task is None:
        return WorkflowStep(
            key=key,
            label=label,
            status=status_override or "PENDING",  # type: ignore[arg-type]
            summary=summary or "尚未开始",
            retryable=False,
            inspectable=False,
            attempt=attempt,
        )
    status = status_override or _TASK_TO_STEP.get(task.status, "PENDING")
    error = _task_error(task)
    if summary is None:
        if status == "RUNNING":
            summary = "正在执行"
        elif status == "WAITING":
            summary = "排队等待执行"
        elif status == "RETRYING":
            summary = "模型调用失败，正在自动重试"
        elif status == "FAILED":
            summary = _error_message(task)
        elif status == "CANCELLED":
            summary = "任务已取消"
        elif status == "DONE":
            summary = "已完成"
        else:
            summary = "尚未开始"
    return WorkflowStep(
        key=key,
        label=label,
        status=status,  # type: ignore[arg-type]
        summary=summary,
        task_id=task.id,
        started_at=task.started_at,
        completed_at=task.completed_at,
        duration_ms=_duration_ms(task),
        cost=(cost_map or {}).get(task.id),
        retryable=bool(retryable and status in ("FAILED", "CANCELLED")),
        inspectable=bool(inspectable and task is not None),
        attempt=attempt,
        error=error,
    )


def _plain_step(
    key: str,
    status: str,
    summary: str,
    *,
    error: dict[str, Any] | None = None,
    retryable: bool = False,
    attempt: int | None = None,
) -> WorkflowStep:
    return WorkflowStep(
        key=key,
        label=_STEP_LABELS[key],
        status=status,  # type: ignore[arg-type]
        summary=summary,
        retryable=retryable,
        inspectable=False,
        attempt=attempt,
        error=error,
    )


def _progress(steps: Sequence[WorkflowStep]) -> WorkflowProgress:
    total = len(steps)
    done = sum(1 for item in steps if item.status in ("DONE", "SKIPPED"))
    percent = round(done / total * 100) if total else 0
    return WorkflowProgress(done=done, total=total, percent=percent)


def _max_dt(*values: datetime | None) -> datetime:
    present = [value for value in values if value is not None]
    return max(present) if present else datetime.now().astimezone()


def snapshot_signature(snapshot: WorkflowSnapshot) -> str:
    """用于 SSE 去重。``updated_at`` 不参与签名，避免仅时间戳变化导致重推。"""
    data = snapshot.model_dump(mode="json")
    data.pop("updated_at", None)
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def _latest_task_of(tasks: Sequence[Task], task_types: Sequence[str]) -> Task | None:
    for task in reversed(tasks):
        if task.task_type in task_types:
            return task
    return None

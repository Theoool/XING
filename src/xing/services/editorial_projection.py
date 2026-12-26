"""编辑流程的状态投影 helper：任务视图、最近任务与 run.state 的 task_ids 记账。

从 ``editorial_service`` 拆出的纯投影/簿记函数：只读 ``tasks``、读写 ``run.state``，
不参与推进决策。``editorial_service`` 仍按原名再导出，调用方不需要改。
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.editorial import control
from xing.editorial.registry import STAGES
from xing.editorial.state import EditorialState, TaskView
from xing.models.editorial import EditorialRun
from xing.models.task import Task
from xing.schemas.editorial import EditorialRunOut, GateFindingOut, GateOut, RunTaskOut


def to_view(task: Task) -> TaskView:
    return TaskView(
        id=task.id,
        task_type=task.task_type,
        status=task.status,
        error=dict(task.error or {}) if task.error else None,
        output=dict(task.output or {}) if task.output else {},
    )


async def latest_task(session: AsyncSession, run: EditorialRun, task_type: str) -> Task | None:
    ids = task_ids(run)
    if not ids:
        return None
    return await session.scalar(
        select(Task)
        .where(Task.id.in_(ids), Task.task_type == task_type)
        .order_by(Task.created_at.desc())
        .limit(1)
    )


def task_ids(run: EditorialRun) -> list[UUID]:
    raw = (run.state or {}).get("task_ids") or []
    result: list[UUID] = []
    for item in raw:
        try:
            result.append(UUID(str(item)))
        except (TypeError, ValueError):
            continue
    return result


def remember(run: EditorialRun, task_id: UUID) -> None:
    state = dict(run.state or {})
    ids = list(state.get("task_ids") or [])
    ids.append(str(task_id))
    state["task_ids"] = ids
    state["last_task_id"] = str(task_id)
    run.state = state



def to_run_out(
    run: EditorialRun,
    state: EditorialState,
    decision: control.Decision,
    tasks: list[Task],
    cost: float,
) -> EditorialRunOut:
    """把 run + describe 结果组装成 API 视图 ``EditorialRunOut``（原 api 层 _to_out）。"""
    spec = STAGES.get(run.stage)
    gate = None
    if state.gate.name and state.gate.name != "无门禁":
        gate = GateOut(
            name=state.gate.name,
            passed=state.gate.passed,
            blocking=state.gate.blocking,
            repairable=state.gate.repairable,
            summary=state.gate.summary,
            findings=[
                GateFindingOut(code=item.code, severity=item.severity, detail=item.detail)
                for item in state.gate.findings
            ],
        )
    return EditorialRunOut(
        id=run.id,
        origin=run.origin,
        stage=run.stage,
        stage_label=spec.label if spec else run.stage,
        status=run.status,
        attempt=run.attempt,
        max_rounds=run.max_rounds,
        max_chars=(run.state or {}).get("max_chars"),
        content_type=(run.state or {}).get("content_type"),
        topic_id=run.topic_id,
        content_id=run.content_id,
        next_action=decision.action,
        next_action_label=decision.label,
        reason=decision.reason,
        gate=gate,
        tasks=[
            RunTaskOut(id=task.id, task_type=task.task_type, status=task.status)
            for task in tasks
        ],
        cost_total=cost,
        updated_at=run.updated_at,
    )


async def run_out(session: AsyncSession, run: EditorialRun) -> EditorialRunOut:
    """describe + run_tasks + to_run_out：api 层一条 run 的完整视图。"""
    # 局部 import：editorial_service 在模块级 import 本模块（避免循环）。
    from xing.services import editorial_service

    state, decision, cost = await editorial_service.describe(session, run)
    tasks = await editorial_service.run_tasks(session, run)
    return to_run_out(run, state, decision, tasks, cost)

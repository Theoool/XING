"""编辑流程的状态投影 helper：任务视图、最近任务与 run.state 的 task_ids 记账。

从 ``editorial_service`` 拆出的纯投影/簿记函数：只读 ``tasks``、读写 ``run.state``，
不参与推进决策。``editorial_service`` 仍按原名再导出，调用方不需要改。
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.editorial.state import TaskView
from xing.models.editorial import EditorialRun
from xing.models.task import Task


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

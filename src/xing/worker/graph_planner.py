"""planner 图的 worker handler 与建任务适配器（D5 / G1：旧 ``agents/planner.py`` 已删）。

``dispatch(step)``：确保「这个 step 及其前置」的任务都在（幂等 ``dedup_key``），
返回该 step 的任务 id。依赖前綴是内容 —— 三个 Send 分支并行跑，谁先谁后都建出
同一套三张任务。

预算分配（plan 20% / 研究 15% / 写作 35% / 审核 10%，合计 80%，留 20% 给重试）
与透传字段是从旧 planner 原样搬过来的 —— 那时它们跟着 handler 走，现在跟着图走。
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any
from uuid import UUID

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.graphs.planner import AGENT_NAME, PLANNER_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.state import current_context
from xing.schemas.task import TaskCreate
from xing.services.task_service import create_task
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler

#: 子任务类型。写成常量而不是字面量散落各处：改链路时只改这里。
RESEARCH = "research_topic"
WRITE = "write_content"
REVIEW = "review_content"

DEFAULT_GOAL_BUDGET = Decimal("2.0")

#: 预算分配比例。和为 0.8，留 0.2 给重试。
ALLOCATION = {
    "plan": Decimal("0.20"),
    RESEARCH: Decimal("0.15"),
    WRITE: Decimal("0.35"),
    REVIEW: Decimal("0.10"),
}


def _decimal(raw: Any, default: Decimal) -> Decimal:
    return Decimal(str(raw)) if raw is not None else default


def _share(budget: Decimal, name: str) -> Decimal:
    """量化到 8 位：agent_runs.max_cost 是 numeric(18,8)，不量化会带出一串小数。"""
    return (budget * ALLOCATION[name]).quantize(Decimal("0.00000001"))


def _passthrough(task: TaskContext) -> dict[str, Any]:
    """从父任务透传的字段。只传「身份与素材」，不传预算 —— 预算是重新分的。"""
    keys = ("actor_id", "topic_id", "decision_id", "title", "content_type", "goal")
    return {key: task.input[key] for key in keys if key in task.input}


async def _create(task: TaskContext, payload: TaskCreate, max_cost: Decimal) -> UUID:
    """建一个子任务：把分配到的预算塞进 ``input.max_cost``，并透传父任务优先级。

    每一步都带 ``dedup_key``：这次执行中途崩溃、整任务重跑，都不会长出第二套任务。
    """
    payload.input.setdefault("max_cost", str(max_cost))
    payload.priority = task.priority
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            created = await create_task(
                session,
                workspace_id=task.workspace_id,
                created_by=task.created_by,
                payload=payload,
            )
    return created.id


class PlannerGraphService:
    """:class:`xing.graphs.planner.PlannerService` 的实现。"""

    def __init__(self, task: TaskContext) -> None:
        self._task = task
        self._budget = _decimal(task.input.get("budget"), DEFAULT_GOAL_BUDGET)
        self._common = _passthrough(task)

    def budget(self) -> dict[str, str]:
        return {name: str(_share(self._budget, name)) for name in ALLOCATION}

    async def dispatch(self, step: str, plan: Mapping[str, object]) -> dict[str, object]:
        run_id = current_context().run_id
        research = await self._ensure_research(plan, run_id)
        if step == "research":
            return {"task_id": str(research)}
        write = await self._ensure_write(plan, run_id, research)
        if step == "write":
            return {"task_id": str(write)}
        review = await self._ensure_review(plan, run_id, research, write)
        return {"task_id": str(review)}

    async def _ensure_research(self, plan: Mapping[str, object], run_id: UUID) -> UUID:
        return await _create(
            self._task,
            TaskCreate(
                task_type=RESEARCH,
                input={
                    **self._common,
                    "brief": str(plan.get("research_brief") or ""),
                    "parent_run_id": str(run_id),
                },
                assigned_agent="researcher",
                dedup_key=f"{self._task.id}:research",
            ),
            _share(self._budget, RESEARCH),
        )

    async def _ensure_write(
        self, plan: Mapping[str, object], run_id: UUID, research: UUID
    ) -> UUID:
        return await _create(
            self._task,
            TaskCreate(
                task_type=WRITE,
                depends_on=[research],
                input={
                    **self._common,
                    "title": str(plan.get("content_title") or ""),
                    "brief": str(plan.get("write_brief") or ""),
                    "parent_run_id": str(run_id),
                    "upstream_task_id": str(research),
                },
                assigned_agent="writer",
                dedup_key=f"{self._task.id}:write",
            ),
            _share(self._budget, WRITE),
        )

    async def _ensure_review(
        self, plan: Mapping[str, object], run_id: UUID, research: UUID, write: UUID
    ) -> UUID:
        return await _create(
            self._task,
            TaskCreate(
                task_type=REVIEW,
                depends_on=[write],
                input={
                    "focus": str(plan.get("review_focus") or ""),
                    "parent_run_id": str(run_id),
                    "upstream_task_id": str(write),
                    "research_task_id": str(research),
                },
                assigned_agent="reviewer",
                dedup_key=f"{self._task.id}:review",
            ),
            _share(self._budget, REVIEW),
        )


@graph_handler("plan_content")
async def plan_content(task: TaskContext) -> dict[str, Any]:
    """``plan_content`` 的图路径（旧 ``agents/planner.py`` 已删除，这里是唯一实现）。"""
    goal = str(task.input.get("goal") or "").strip()
    if not goal:
        raise NonRetryableError("plan_content 需要 input.goal", code="MISSING_GOAL")
    out = await invoke_graph(
        PLANNER_GRAPH,
        task,
        agent_name=AGENT_NAME,
        input={"goal": goal, "budget": str(task.input.get("budget") or "")},
        goal=goal[:2000],
        max_steps=4,
        max_cost=_share(_decimal(task.input.get("budget"), DEFAULT_GOAL_BUDGET), "plan"),
        service=PlannerGraphService(task),
    )
    result = dict(out.get("result") or {})
    result["run_id"] = str(out.get("run_id") or "")
    return result


__all__ = ["ALLOCATION", "PlannerGraphService", "plan_content"]

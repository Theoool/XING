"""planner 图的 worker handler 与建任务适配器（D5）。

``dispatch(step)``：确保「这个 step 及其前置」的任务都在（幂等 ``dedup_key``），
返回该 step 的任务 id。依赖前綴是内容 —— 三个 Send 分支并行跑，谁先谁后都建出
同一套三张任务；预算分配与透传字段沿用旧 ``agents/planner.py`` 的同一套算法。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from xing.agents import planner as legacy
from xing.core.errors import NonRetryableError
from xing.graphs.planner import AGENT_NAME, PLANNER_GRAPH
from xing.graphs.runtime import invoke_graph
from xing.graphs.state import current_context
from xing.schemas.task import TaskCreate
from xing.worker.context import TaskContext
from xing.worker.handlers import graph_handler


class PlannerGraphService:
    """:class:`xing.graphs.planner.PlannerService` 的实现（复用旧 planner 的建任务 helper）。"""

    def __init__(self, task: TaskContext) -> None:
        self._task = task
        self._budget = legacy._decimal(task.input.get("budget"), legacy.DEFAULT_GOAL_BUDGET)
        self._common = legacy._passthrough(task)

    def budget(self) -> dict[str, str]:
        return {name: str(legacy._share(self._budget, name)) for name in legacy.ALLOCATION}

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
        return await legacy._create(
            self._task,
            TaskCreate(
                task_type=legacy.RESEARCH,
                input={
                    **self._common,
                    "brief": str(plan.get("research_brief") or ""),
                    "parent_run_id": str(run_id),
                },
                assigned_agent="researcher",
                dedup_key=f"{self._task.id}:research",
            ),
            legacy._share(self._budget, legacy.RESEARCH),
        )

    async def _ensure_write(self, plan: Mapping[str, object], run_id: UUID, research: UUID) -> UUID:
        return await legacy._create(
            self._task,
            TaskCreate(
                task_type=legacy.WRITE,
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
            legacy._share(self._budget, legacy.WRITE),
        )

    async def _ensure_review(
        self, plan: Mapping[str, object], run_id: UUID, research: UUID, write: UUID
    ) -> UUID:
        return await legacy._create(
            self._task,
            TaskCreate(
                task_type=legacy.REVIEW,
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
            legacy._share(self._budget, legacy.REVIEW),
        )


@graph_handler("plan_content")
async def plan_content(task: TaskContext) -> dict[str, Any]:
    """``agent_backend={"plan_content": "langgraph"}`` 时走的图路径。"""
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
        max_cost=legacy._share(
            legacy._decimal(task.input.get("budget"), legacy.DEFAULT_GOAL_BUDGET), "plan"
        ),
        service=PlannerGraphService(task),
    )
    result = dict(out.get("result") or {})
    result["run_id"] = str(out.get("run_id") or "")
    return result


__all__ = ["PlannerGraphService", "plan_content"]

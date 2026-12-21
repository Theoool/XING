"""planner：一条 goal → 计划 → 扇出三张子任务（task_type=plan_content，D5）。

```
START → plan ─(Send ×3)→ dispatch[research|write|review] → finish → END
```

三步链路（调研 → 写作 → 审核）是**代码常量**，模型只决定每步做什么（三段 brief）——
与旧 ``agents/planner.py`` 同一条边界（通用 DAG 只带来漏步与成环，零收益）。

扇出用 ``Send``：三张子任务**并行派发**。依赖不是靠顺序建出来的，而是每个
dispatch 自己「补齐前缀」—— 写任务会先确保调研任务在（``create_task`` 的
``dedup_key`` 幂等），审核任务会先确保前两张在。所以三条分支以任意顺序跑完，
结果都是同一套任务，不会因为并行而漏依赖或建重复。
"""

from __future__ import annotations

import operator
from collections.abc import Mapping
from typing import Annotated, Any, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send

from xing.core.errors import NonRetryableError
from xing.graphs.state import GraphContext
from xing.llm.ledger import record_plan
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.planner import PROMPT as PLANNER_PROMPT
from xing.schemas.planner import ContentPlan

#: 与旧 ``agents/planner.py`` 的 ``AGENT_NAME`` 保持一致（``agent_runs.agent_name`` 审计口径不变）。
AGENT_NAME = "orchestrator"

#: 固定三步。顺序即依赖方向（research → write → review）。
STEPS: tuple[str, ...] = ("research", "write", "review")

#: 每步的 key 名（结果字典里的字段名）。
STEP_KEYS: dict[str, str] = {
    "research": "research_task_id",
    "write": "write_task_id",
    "review": "review_task_id",
}


class PlannerService(Protocol):
    """图与「建任务」之间的唯一接口（实现见 ``worker/graph_planner.py``）。"""

    async def dispatch(self, step: str, plan: Mapping[str, object]) -> dict[str, object]: ...

    def budget(self) -> dict[str, str]: ...


class PlannerState(TypedDict, total=False):
    goal: str
    budget: str
    content_title: str
    research_brief: str
    write_brief: str
    review_focus: str
    created: Annotated[list[dict[str, object]], operator.add]
    result: dict[str, object]


async def plan(state: PlannerState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """想清楚三步各做什么（一次结构化调用）。"""
    chat = runtime.context.model(LlmPurpose.PLAN, max_output_tokens=1200, prompt=PLANNER_PROMPT)
    llm = structured(chat, ContentPlan)
    messages = await PLANNER_PROMPT.ainvoke({"goal": str(state.get("goal") or "")})
    out = await llm.ainvoke(messages)
    plan = {
        "content_title": out.content_title,
        "research_brief": out.research_brief,
        "write_brief": out.write_brief,
        "review_focus": out.review_focus,
    }
    # agent_runs.plan：这次执行当初打算做什么（与旧 planner 的 record_plan 同口径）
    await record_plan(runtime.context.run_id, plan)
    return plan


def fan_out(state: PlannerState) -> list[Send]:
    """三张子任务并行派发。Send 的载荷就是 dispatch 节点的入参，所以要带全量计划。"""
    fields = ("goal", "content_title", "research_brief", "write_brief", "review_focus")
    payload: dict[str, object] = {key: state.get(key, "") for key in fields}
    return [Send("dispatch", {"step": step, **payload}) for step in STEPS]


async def dispatch(state: PlannerState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """派发一张子任务（service 负责补齐依赖前缀 + 幂等建任务）。

    Send 的载荷就是节点入参：``step`` 只在载荷里，不是图 state 的字段。
    """
    service = runtime.context.service
    if service is None:
        raise NonRetryableError("planner 图缺少 service 适配器", code="MISSING_SERVICE")
    payload: dict[str, Any] = dict(state)
    step = str(payload.get("step") or "")
    if step not in STEPS:
        raise NonRetryableError(f"未知的派发步骤: {step}", code="BAD_PLAN_STEP")
    out = await service.dispatch(step, payload)  # type: ignore[attr-defined]
    return {"created": [{"step": step, **out}]}


async def finish(state: PlannerState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """把三张子任务的 id 收成与旧实现同形的结果。"""
    service = runtime.context.service
    created = [item for item in (state.get("created") or []) if isinstance(item, dict)]
    by_step = {str(item.get("step")): item for item in created}
    result: dict[str, object] = {
        "content_title": state.get("content_title"),
        "budget": service.budget() if service is not None else {},  # type: ignore[attr-defined]
    }
    for step, key in STEP_KEYS.items():
        result[key] = str((by_step.get(step) or {}).get("task_id") or "")
    return {"result": result}


def build() -> CompiledStateGraph[PlannerState, GraphContext, PlannerState, PlannerState]:
    graph: StateGraph[PlannerState, GraphContext, PlannerState, PlannerState] = StateGraph(
        PlannerState, context_schema=GraphContext
    )
    graph.add_node("plan", plan)
    graph.add_node("dispatch", dispatch)
    graph.add_node("finish", finish)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", fan_out, ["dispatch"])
    graph.add_edge("dispatch", "finish")
    graph.add_edge("finish", END)
    return graph.compile()


PLANNER_GRAPH = build()

__all__ = [
    "AGENT_NAME",
    "PLANNER_GRAPH",
    "STEP_KEYS",
    "STEPS",
    "PlannerService",
    "PlannerState",
    "build",
    "fan_out",
]

"""illustrator：配图槽位图（库/网 → 视觉 → 决策 → 生成 → 挂图，task_type=illustrate_slot，D4）。

一个槽位的流程画成图（旧 ``illustrator._illustrate_slot`` 是一段 170 行的 if/elif）：

    START → open → search → inspect → decide
      ├─(USE_LIBRARY)→ use_library ─┐
      ├─(USE_WEB)────→ use_web ─────┤→ attach → finish → END
      ├─(GENERATE)───→ generate ────┤
      └─(SKIP/未知)──→ skip ────────→ END

三件事在节点里，而不是藏在 service 里：

- ``decide`` 之后的**路由**（选库 / 选网 / 生成 / 跳过）是一条显式条件边；
- ``generate`` 失败（模型/生图不可用）走回退：``best_existing_fallback`` 再决定用哪张既有素材；
- ``attach`` 之后统一 ``finish``（写槽位终态、返回结果摘要）。

边界：IO 全在 ``context.service``（``worker/graph_illustrator.py`` 的适配器，
复用旧 illustrator 的 helper）；节点只做判断与拼装。stub 环境下决策走启发式，
所以这条图可以离线确定性测试。
"""

from __future__ import annotations

from typing import Any, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.core.errors import NonRetryableError
from xing.graphs.state import GraphContext

AGENT_NAME = "illustrator"

#: 决策的四种去向（与旧 ``SlotDecision.action`` 同口径）。
ACTIONS: tuple[str, ...] = ("USE_LIBRARY", "USE_WEB", "GENERATE", "SKIP")


class IllustratorService(Protocol):
    """图与「素材/落库」之间的唯一接口（实现见 ``worker/graph_illustrator.py``）。"""

    async def open(self, payload: Any) -> dict[str, Any]: ...
    async def search(self) -> dict[str, Any]: ...
    async def inspect(self) -> dict[str, Any]: ...
    async def decide(self) -> dict[str, Any]: ...
    async def materialize(self, decision: dict[str, Any]) -> dict[str, Any]: ...
    async def attach(self, state: dict[str, Any]) -> dict[str, Any]: ...
    async def finish(self, state: dict[str, Any]) -> dict[str, Any]: ...


class IllustratorState(TypedDict, total=False):
    task_id: str
    input: dict[str, object]
    slot_id: str
    auto_attach: bool
    library_count: int
    web_count: int
    inspected: dict[str, object]
    decision: dict[str, object]
    #: materialize 的结果：asset_id / source_type / score / vision_score / reason
    picked: dict[str, object]
    result: dict[str, object]


def _service(runtime: Runtime[GraphContext]) -> Any:
    service = runtime.context.service
    if service is None:
        raise NonRetryableError("illustrator 图缺少 service 适配器", code="MISSING_SERVICE")
    return service


# ---------------------------------------------------------------- 节点


async def open_slot(state: IllustratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """取槽位上下文并把槽位标 RUNNING。"""
    out = await _service(runtime).open(dict(state.get("input") or {}))
    return {**out, "library_count": 0, "web_count": 0, "inspected": {}, "picked": {}}


async def search(state: IllustratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """两路检索：自有素材库（便宜）+ 网络（贵）。"""
    out = await _service(runtime).search()
    return {
        "library_count": int(out.get("library_count") or 0),
        "web_count": int(out.get("web_count") or 0),
    }


async def inspect(state: IllustratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """视觉复核：只对排名靠前的候选做（钱花在刀刃上）。"""
    out = await _service(runtime).inspect()
    return {"inspected": out}


async def decide(state: IllustratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """决策：选哪张 / 生成 / 跳过。stub 环境走启发式，真实环境问模型。"""
    decision = await _service(runtime).decide()
    return {"decision": decision}


def route_after_decide(state: IllustratorState) -> str:
    """四种去向的显式路由；不认识的 action 一律跳过（不能拿去生成）。"""
    action = str((state.get("decision") or {}).get("action") or "SKIP")
    if action == "USE_LIBRARY":
        return "use_library"
    if action == "USE_WEB":
        return "use_web"
    if action == "GENERATE":
        return "generate"
    return "skip"


async def use_library(state: IllustratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """用素材库里的那张（不需要下载）。"""
    picked = await _service(runtime).materialize(
        dict(state.get("decision") or {}) | {"action": "USE_LIBRARY"}
    )
    return {"picked": picked}


async def use_web(state: IllustratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """用网络结果：下载 + 存库 + 合规留痕。"""
    picked = await _service(runtime).materialize(
        dict(state.get("decision") or {}) | {"action": "USE_WEB"}
    )
    return {"picked": picked}


async def generate(state: IllustratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """AI 生图；失败就退回既有素材（``best_existing_fallback``）。"""
    picked = await _service(runtime).materialize(
        dict(state.get("decision") or {}) | {"action": "GENERATE"}
    )
    return {"picked": picked, "decision": picked.get("decision") or state.get("decision")}


async def attach(state: IllustratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """把选中的素材挂成候选（够分且允许才自动采用），结果摘要落 result。"""
    out = await _service(runtime).attach(dict(state))
    return {"result": out}


async def skip(state: IllustratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """没有可用素材 / 决策就是跳过：只记结果，不挂图。"""
    return {"picked": {}, "result": await _service(runtime).finish(dict(state))}


async def finish(state: IllustratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """收尾：槽位终态由 service 落（成功时原样返回 attach 的结果摘要）。"""
    return {"result": await _service(runtime).finish(dict(state))}


# ---------------------------------------------------------------- 构图


def build() -> CompiledStateGraph[
    IllustratorState, GraphContext, IllustratorState, IllustratorState
]:
    graph: StateGraph[IllustratorState, GraphContext, IllustratorState, IllustratorState] = (
        StateGraph(IllustratorState, context_schema=GraphContext)
    )
    graph.add_node("open", open_slot)
    graph.add_node("search", search)
    graph.add_node("inspect", inspect)
    graph.add_node("decide", decide)
    graph.add_node("use_library", use_library)
    graph.add_node("use_web", use_web)
    graph.add_node("generate", generate)
    graph.add_node("attach", attach)
    graph.add_node("skip", skip)
    graph.add_node("finish", finish)
    graph.add_edge(START, "open")
    graph.add_edge("open", "search")
    graph.add_edge("search", "inspect")
    graph.add_edge("inspect", "decide")
    graph.add_conditional_edges(
        "decide",
        route_after_decide,
        {
            "use_library": "use_library",
            "use_web": "use_web",
            "generate": "generate",
            "skip": "skip",
        },
    )
    graph.add_edge("use_library", "attach")
    graph.add_edge("use_web", "attach")
    graph.add_edge("generate", "attach")
    graph.add_edge("attach", "finish")
    graph.add_edge("skip", END)
    graph.add_edge("finish", END)
    return graph.compile()


ILLUSTRATOR_GRAPH = build()

__all__ = [
    "ACTIONS",
    "AGENT_NAME",
    "ILLUSTRATOR_GRAPH",
    "ILLUSTRATOR_PLAN_GRAPH",
    "IllustratorPlanService",
    "IllustratorService",
    "IllustratorState",
    "PlanState",
    "build",
    "build_plan_graph",
    "route_after_decide",
]


# ================================================================ content 级
# illustrate_content：正文 → 配图计划 → 槽位 → 串行排 illustrate_slot 任务。
# 与槽位图同模块（一个 agent 一个模块），但流程是另一张图。


class IllustratorPlanService(Protocol):
    """content 级流程的服务接口（实现见 ``worker/graph_illustrator.py``）。"""

    async def load(self, payload: Any) -> dict[str, Any]: ...
    async def plan(self) -> dict[str, Any]: ...
    async def persist(self) -> dict[str, Any]: ...


class PlanState(TypedDict, total=False):
    input: dict[str, object]
    content_id: str
    version_number: int
    max_inline: int
    style_key: str
    used_fallback: bool
    slot_count: int
    result: dict[str, object]


async def plan_load(state: PlanState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """读正文/版本/段落，把入参(上限、风格、来源偏好)解析出来。"""
    out = await _service(runtime).load(dict(state.get("input") or {}))
    return {**out, "input": dict(state.get("input") or {})}


async def plan_decide(state: PlanState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """出配图计划：stub 走规则版；真实环境问模型，并校正形状（封面 1 张 + 内文）。"""
    out = await _service(runtime).plan()
    return {
        "used_fallback": bool(out.get("used_fallback")),
        "slot_count": int(out.get("slot_count") or 0),
    }


async def plan_persist(state: PlanState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """落槽位（形状不合法时退回规则版）并串行排 illustrate_slot 任务。"""
    out = await _service(runtime).persist()
    return {"result": out}


def build_plan_graph() -> CompiledStateGraph[PlanState, GraphContext, PlanState, PlanState]:
    graph: StateGraph[PlanState, GraphContext, PlanState, PlanState] = StateGraph(
        PlanState, context_schema=GraphContext
    )
    graph.add_node("load", plan_load)
    graph.add_node("plan", plan_decide)
    graph.add_node("persist", plan_persist)
    graph.add_edge(START, "load")
    graph.add_edge("load", "plan")
    graph.add_edge("plan", "persist")
    graph.add_edge("persist", END)
    return graph.compile()


ILLUSTRATOR_PLAN_GRAPH = build_plan_graph()

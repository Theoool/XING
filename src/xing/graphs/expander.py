"""expander：检索→立场→缺阵营补采→候选（task_type=expand_topics）。

输入：种子事件/方向、数量；输出：topic_ids、立场/补采统计。
失败：无舆论材料/引文全不合法/无候选引用立场 → NonRetryableError
边界：最多一轮补采（round + recursion_limit 双保险）；IO 只经 context.service。
"""

from __future__ import annotations

import json
from typing import cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.core.errors import NonRetryableError
from xing.graphs import expander_helpers as helper
from xing.graphs.expander_helpers import (
    ground_candidates,
    merge_stances,
    route_after_stances,
    route_after_supplement,
    validate_stances,
)
from xing.graphs.expander_types import (
    AGENT_NAME,
    MAX_OUTPUT_TOKENS_CANDIDATES,
    MAX_OUTPUT_TOKENS_QUERIES,
    MAX_OUTPUT_TOKENS_STANCES,
    MIN_CAMPS,
    MIN_STANCES,
    ExpanderService,
    ExpanderState,
)
from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.expander import (
    CANDIDATES_PROMPT,
    PLAN_PROMPT,
    STANCES_PROMPT,
    SUPPLEMENT_PROMPT,
)
from xing.schemas.expander import GroundedCandidates, OpinionPlan, StanceSet
from xing.schemas.search_doc import SearchDocState


def _ops(runtime: Runtime[GraphContext]) -> ExpanderService:
    if runtime.context.service is None:
        raise RuntimeError("expander 需要 GraphContext.service")
    return cast(ExpanderService, runtime.context.service)


async def load_seed(state: ExpanderState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    ops = _ops(runtime)
    resolved = await ops.resolve_seed(
        {
            "seed_type": str(state.get("seed_type") or "event"),
            "event_id": state.get("seed_event_id"),
            "direction": state.get("direction") if "direction" in state else "",
        }
    )
    return {
        "seed_text": str(resolved.get("seed_text") or ""),
        "seed_event_id": resolved.get("seed_event_id"),
        "strategy": await ops.strategy(),
        "round": 0,
    }


async def plan_queries(state: ExpanderState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    chat = runtime.context.model(
        LlmPurpose.PLAN, prompt=PLAN_PROMPT, max_output_tokens=MAX_OUTPUT_TOKENS_QUERIES
    )
    llm = structured(chat, OpinionPlan, prompt=PLAN_PROMPT)
    prompt_value = await PLAN_PROMPT.ainvoke({"seed": str(state.get("seed_text") or "")})
    return {"plan": await llm.ainvoke(prompt_value)}


async def search_initial(state: ExpanderState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    ops = _ops(runtime)
    result = await ops.initial_search(state["plan"], str(state.get("seed_text") or ""))
    docs = [
        SearchDocState.model_validate(item) for item in cast(list[object], result.get("docs") or [])
    ]
    if not docs:
        raise NonRetryableError(
            "检索没有返回任何舆论材料，无法建立立场池", code="NO_OPINION_SOURCE"
        )
    return {"docs": docs, "provider": str(result.get("provider") or "unknown")}


async def extract_stances(
    state: ExpanderState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    docs = list(state.get("docs") or [])
    chat = runtime.context.model(
        LlmPurpose.ANALYZE, prompt=STANCES_PROMPT, max_output_tokens=MAX_OUTPUT_TOKENS_STANCES
    )
    llm = structured(chat, StanceSet, prompt=STANCES_PROMPT)
    prompt_value = await STANCES_PROMPT.ainvoke(
        {"seed": str(state.get("seed_text") or ""), "docs": helper.render_docs(docs)}
    )
    raw = await llm.ainvoke(prompt_value)
    stances, dropped = validate_stances(raw, docs)
    if not stances:
        raise NonRetryableError("立场抽取没有一条引文通过机检", code="NO_STANCE_EXTRACTED")
    missing = helper.missing_camps(stances)
    return {
        "stances": stances,
        "dropped_stances": dropped,
        "missing_before": missing,
        "missing_after": missing,
    }


async def search_supplement(
    state: ExpanderState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    queries = helper.supplement_queries(
        str(state.get("seed_text") or ""), list(state.get("missing_after") or [])
    )
    if not queries:
        return {"round": 1, "supplement_queries": [], "supplement_docs": []}
    exclude = [item.identity for item in state.get("docs") or []]
    result = await _ops(runtime).supplement_search(queries, exclude)
    docs = [
        SearchDocState.model_validate(item) for item in cast(list[object], result.get("docs") or [])
    ]
    return {
        "round": 1,
        "supplement_queries": queries,
        "supplement_docs": docs,
        "provider": str(result.get("provider") or state.get("provider") or "unknown"),
    }


async def extract_supplement(
    state: ExpanderState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    docs = list(state.get("supplement_docs") or [])
    if not docs:
        return {}
    chat = runtime.context.model(
        LlmPurpose.ANALYZE, prompt=SUPPLEMENT_PROMPT, max_output_tokens=MAX_OUTPUT_TOKENS_STANCES
    )
    llm = structured(chat, StanceSet, prompt=SUPPLEMENT_PROMPT)
    prompt_value = await SUPPLEMENT_PROMPT.ainvoke(
        {"seed": str(state.get("seed_text") or ""), "docs": helper.render_docs(docs)}
    )
    raw = await llm.ainvoke(prompt_value)
    accepted, dropped = validate_stances(raw, docs)
    merged, duplicates = merge_stances(list(state.get("stances") or []), accepted)
    return {
        "stances": merged,
        "supplement_stances": accepted,
        "supplement_dropped": dropped,
        "supplement_duplicate": duplicates,
        "dropped_stances": int(state.get("dropped_stances") or 0) + dropped,
        "missing_after": helper.missing_camps(merged),
    }


async def generate_candidates(
    state: ExpanderState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    stances = list(state.get("stances") or [])
    labels = {item.label for item in stances}
    camps = {item.camp for item in stances}
    if state.get("provider") != "stub" and (len(labels) < MIN_STANCES or len(camps) < MIN_CAMPS):
        missing_after = list(state.get("missing_after") or [])
        suffix = (
            f"（补采一轮后仍缺 {'、'.join(missing_after)}）"
            if state.get("round") and missing_after
            else ""
        )
        raise NonRetryableError(
            f"舆论样本不足以支撑选题：只有 {len(labels)} 个立场 / {len(camps)} 个阵营{suffix}",
            code="OPINION_TOO_THIN",
        )
    chat = runtime.context.model(
        LlmPurpose.GENERATE,
        prompt=CANDIDATES_PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS_CANDIDATES,
    )
    llm = structured(chat, GroundedCandidates, prompt=CANDIDATES_PROMPT)
    strategy = (
        json.dumps(state.get("strategy"), ensure_ascii=False)[:1200]
        if state.get("strategy")
        else ""
    )
    prompt_value = await CANDIDATES_PROMPT.ainvoke(
        {
            "seed": str(state.get("seed_text") or ""),
            "stances": helper.render_stances(stances),
            "count": int(state.get("count") or 6),
            "strategy": f"\n账号定位：{strategy}" if strategy else "",
        }
    )
    result = await llm.ainvoke(prompt_value)
    grounded, dropped = ground_candidates(result, stances)
    if not grounded:
        raise NonRetryableError("没有任何候选引用到有效的舆论立场", code="NO_GROUNDED_CANDIDATE")
    return {"grounded": grounded, "dropped_candidates": dropped}


async def persist_result(state: ExpanderState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    result = await _ops(runtime).persist(dict(state))
    return {"topic_ids": [str(item) for item in cast(list[object], result.get("topic_ids") or [])]}


def build_graph() -> CompiledStateGraph[ExpanderState, GraphContext, ExpanderState, ExpanderState]:
    graph = StateGraph(ExpanderState, context_schema=GraphContext)
    graph.add_node("load_seed", load_seed)
    graph.add_node("plan_queries", plan_queries)
    graph.add_node("search_initial", search_initial)
    graph.add_node("extract_stances", extract_stances)
    graph.add_node("search_supplement", search_supplement)
    graph.add_node("extract_supplement", extract_supplement)
    graph.add_node("generate_candidates", generate_candidates)
    graph.add_node("persist_result", persist_result)
    graph.add_edge(START, "load_seed")
    graph.add_edge("load_seed", "plan_queries")
    graph.add_edge("plan_queries", "search_initial")
    graph.add_edge("search_initial", "extract_stances")
    graph.add_conditional_edges(
        "extract_stances",
        route_after_stances,
        {"search_supplement": "search_supplement", "generate_candidates": "generate_candidates"},
    )
    graph.add_conditional_edges(
        "search_supplement",
        route_after_supplement,
        {"extract_supplement": "extract_supplement", "generate_candidates": "generate_candidates"},
    )
    graph.add_edge("extract_supplement", "generate_candidates")
    graph.add_edge("generate_candidates", "persist_result")
    graph.add_edge("persist_result", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = [
    "AGENT_NAME",
    "GRAPH",
    "ExpanderState",
    "build_graph",
    "ground_candidates",
    "merge_stances",
    "validate_stances",
]

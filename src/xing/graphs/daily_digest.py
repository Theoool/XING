"""daily_digest：活动 → 工作摘要（task_type=build_daily_digest）。

输入：当天活动文本
输出：DigestDraft
失败：模型输出不合 schema → InvalidOutput；handler 可降级为确定性摘要
边界：活动查询与 digest 落库由 service 完成，节点只做总结。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.daily_digest import PROMPT
from xing.schemas.digest import DigestDraft

AGENT_NAME = "daily_digest"
MAX_OUTPUT_TOKENS = 600


class DailyDigestState(TypedDict, total=False):
    events: str
    draft: DigestDraft


async def summarize_day(
    state: DailyDigestState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """单节点：只根据给定活动写摘要与开放事项。"""
    chat = runtime.context.model(
        LlmPurpose.ANALYZE,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, DigestDraft, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke({"events": str(state.get("events") or "")})
    return {"draft": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[
    DailyDigestState, GraphContext, DailyDigestState, DailyDigestState
]:
    graph = StateGraph(DailyDigestState, context_schema=GraphContext)
    graph.add_node("summarize_day", summarize_day)
    graph.add_edge(START, "summarize_day")
    graph.add_edge("summarize_day", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = ["AGENT_NAME", "GRAPH", "DailyDigestState", "build_graph", "summarize_day"]

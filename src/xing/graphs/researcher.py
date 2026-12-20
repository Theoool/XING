"""researcher：调研 brief → 可引用事实摘要（task_type=research_topic）。

输入：调研 brief
输出：ResearchResult
失败：模型输出不合 schema → InvalidOutput
边界：摘要不包含真实网页抓取；落库由业务层完成。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.researcher import PROMPT
from xing.schemas.research import ResearchResult

AGENT_NAME = "researcher"
MAX_OUTPUT_TOKENS = 1200


class ResearcherState(TypedDict, total=False):
    brief: str
    result: ResearchResult


async def summarize_research(
    state: ResearcherState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """单节点：输出事实摘要、关键词与来源备注。"""
    chat = runtime.context.model(
        LlmPurpose.GENERATE,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, ResearchResult, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke({"brief": str(state.get("brief") or "")})
    return {"result": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[
    ResearcherState, GraphContext, ResearcherState, ResearcherState
]:
    graph = StateGraph(ResearcherState, context_schema=GraphContext)
    graph.add_node("summarize_research", summarize_research)
    graph.add_edge(START, "summarize_research")
    graph.add_edge("summarize_research", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = ["AGENT_NAME", "GRAPH", "ResearcherState", "build_graph", "summarize_research"]

"""titles：从成稿生成标题、摘要与封面文案（task_type=generate_titles）。

输入：原标题、正文、简报与标题风格档案
输出：TitleCandidates
失败：模型输出不合 schema → InvalidOutput；由 handler 降级为原标题
边界：标题承诺必须来自正文，节点不读写 content 表。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.titles import PROMPT
from xing.schemas.titles import TitleCandidates

AGENT_NAME = "title_editor"
MAX_OUTPUT_TOKENS = 1200
MAX_BODY_CHARS = 6000


class TitlesState(TypedDict, total=False):
    title: str
    body: str
    brief: str
    style: str
    candidates: TitleCandidates


def render_inputs(state: TitlesState) -> dict[str, str]:
    return {
        "title": str(state.get("title") or ""),
        "body": str(state.get("body") or "")[:MAX_BODY_CHARS],
        "brief": str(state.get("brief") or "")[:1500],
        "style": str(state.get("style") or ""),
    }


async def generate_title_candidates(
    state: TitlesState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """单节点：只根据正文实际内容产出标题承诺。"""
    chat = runtime.context.model(
        LlmPurpose.GENERATE,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, TitleCandidates, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke(render_inputs(state))
    return {"candidates": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[TitlesState, GraphContext, TitlesState, TitlesState]:
    graph = StateGraph(TitlesState, context_schema=GraphContext)
    graph.add_node("generate_title_candidates", generate_title_candidates)
    graph.add_edge(START, "generate_title_candidates")
    graph.add_edge("generate_title_candidates", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = [
    "AGENT_NAME",
    "GRAPH",
    "TitlesState",
    "build_graph",
    "generate_title_candidates",
    "render_inputs",
]

"""rewriter：只改指定段落或整篇改写（task_type=rewrite_segment / rewrite_content）。

输入：改写模式、指令、原文、简报、风格与证据
输出：RewriteDraft
失败：模型输出不合 schema → InvalidOutput；业务层处理 no-change
边界：坐标定位、hash 校验与版本保存都在业务层，节点只产出新文本。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.rewriter import PROMPT
from xing.schemas.rewrite import RewriteDraft

AGENT_NAME = "rewriter"
MAX_OUTPUT_TOKENS = 1600


class RewriterState(TypedDict, total=False):
    mode: str
    position: str
    instruction: str
    brief: str
    style: str
    format_rules: str
    evidence: str
    body: str
    draft: RewriteDraft


def render_inputs(state: RewriterState) -> dict[str, str]:
    return {
        "mode": str(state.get("mode") or "segment"),
        "position": str(state.get("position") or ""),
        "instruction": str(state.get("instruction") or ""),
        "brief": str(state.get("brief") or "（无）"),
        "style": str(state.get("style") or "（无）"),
        "format_rules": str(state.get("format_rules") or "（无）"),
        "evidence": str(state.get("evidence") or "（无）"),
        "body": str(state.get("body") or ""),
    }


async def rewrite_text(state: RewriterState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """单节点：按服务端给定坐标改写，不自行重数段落。"""
    chat = runtime.context.model(
        LlmPurpose.GENERATE,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, RewriteDraft, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke(render_inputs(state))
    return {"draft": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[RewriterState, GraphContext, RewriterState, RewriterState]:
    graph = StateGraph(RewriterState, context_schema=GraphContext)
    graph.add_node("rewrite_text", rewrite_text)
    graph.add_edge(START, "rewrite_text")
    graph.add_edge("rewrite_text", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = ["AGENT_NAME", "GRAPH", "RewriterState", "build_graph", "render_inputs", "rewrite_text"]

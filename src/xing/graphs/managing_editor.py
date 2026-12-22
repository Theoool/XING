"""managing_editor：门禁失败后的边缘判断（editorial/managing_editor.consult）。

单节点图：把「阶段 / 门禁摘要 / findings / 轮次 / 允许动作」拼好的 prompt 交给
结构化输出 ``EditorChoice``。真正的规则判断在 :mod:`xing.editorial.control`，
这里只补 G6-LOW_BANDWIDTH / G3-NO_COUNTER 两种 edge。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.managing_editor import PROMPT
from xing.schemas.editorial import EditorChoice

AGENT_NAME = "managing_editor"
MAX_OUTPUT_TOKENS = 300


class ManagingEditorState(TypedDict, total=False):
    prompt: str
    choice: dict[str, object]


async def decide(
    state: ManagingEditorState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """一次受限判断：只从调用方允许的动作里选，输出形状由 EditorChoice 约束。"""
    chat = runtime.context.model(
        LlmPurpose.TOOL_DECISION,
        max_output_tokens=MAX_OUTPUT_TOKENS,
        prompt=PROMPT,
    )
    llm = structured(chat, EditorChoice, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke({"prompt": str(state.get("prompt") or "")})
    choice = await llm.ainvoke(prompt_value)
    return {"choice": choice.model_dump(mode="json")}


def build() -> CompiledStateGraph[
    ManagingEditorState, GraphContext, ManagingEditorState, ManagingEditorState
]:
    graph: StateGraph[
        ManagingEditorState, GraphContext, ManagingEditorState, ManagingEditorState
    ] = StateGraph(ManagingEditorState, context_schema=GraphContext)
    graph.add_node("decide", decide)
    graph.add_edge(START, "decide")
    graph.add_edge("decide", END)
    return graph.compile()


GRAPH = build()

__all__ = ["AGENT_NAME", "GRAPH", "ManagingEditorState", "build", "decide"]

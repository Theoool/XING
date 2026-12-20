"""idea_generator：信号 → 候选创意（task_type=generate_ideas）。

输入：会话上下文、信号材料、拒绝角度与交接信息
输出：IdeaBatch（引用和字段完整性待业务层机检）
失败：模型输出不合 schema → InvalidOutput
边界：不读写 creative_signals / creative_ideas；落库与去重由 handler 负责。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.idea_generator import PROMPT
from xing.schemas.creative import IdeaBatch

AGENT_NAME = "idea_generator"
MAX_OUTPUT_TOKENS = 6000


class IdeaGeneratorState(TypedDict, total=False):
    context: str
    signals: str
    rejected: str
    carry: str
    batch: IdeaBatch


async def generate_ideas(
    state: IdeaGeneratorState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """单节点：只从信号材料组合创意，不直接引用数据库。"""
    chat = runtime.context.model(
        LlmPurpose.IDEATE,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, IdeaBatch, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke(
        {
            "context": str(state.get("context") or ""),
            "signals": str(state.get("signals") or ""),
            "rejected": str(state.get("rejected") or "（无）"),
            "carry": str(state.get("carry") or "（无）"),
        }
    )
    return {"batch": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[
    IdeaGeneratorState, GraphContext, IdeaGeneratorState, IdeaGeneratorState
]:
    graph = StateGraph(IdeaGeneratorState, context_schema=GraphContext)
    graph.add_node("generate_ideas", generate_ideas)
    graph.add_edge(START, "generate_ideas")
    graph.add_edge("generate_ideas", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = ["AGENT_NAME", "GRAPH", "IdeaGeneratorState", "build_graph", "generate_ideas"]

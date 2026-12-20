"""signal_miner：从原子中挖掘创作信号（task_type=mine_signals）。

输入：会话上下文、原子材料与交接信息
输出：SignalBatch（引文待业务层做完全匹配机检）
失败：模型输出不合 schema → InvalidOutput
边界：不读写 creative_sessions；状态回退与落库由 handler 负责。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.signal_miner import PROMPT
from xing.schemas.creative import SignalBatch

AGENT_NAME = "signal_miner"
MAX_OUTPUT_TOKENS = 3000


class SignalMinerState(TypedDict, total=False):
    context: str
    atoms: str
    carry: str
    batch: SignalBatch


async def mine_signal_candidates(
    state: SignalMinerState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """单节点：只在已给原子之间找关系，不读原文。"""
    chat = runtime.context.model(
        LlmPurpose.SIGNAL,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, SignalBatch, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke(
        {
            "context": str(state.get("context") or ""),
            "atoms": str(state.get("atoms") or ""),
            "carry": str(state.get("carry") or "（无）"),
        }
    )
    return {"batch": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[
    SignalMinerState, GraphContext, SignalMinerState, SignalMinerState
]:
    graph = StateGraph(SignalMinerState, context_schema=GraphContext)
    graph.add_node("mine_signal_candidates", mine_signal_candidates)
    graph.add_edge(START, "mine_signal_candidates")
    graph.add_edge("mine_signal_candidates", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = [
    "AGENT_NAME",
    "GRAPH",
    "SignalMinerState",
    "build_graph",
    "mine_signal_candidates",
]

"""memory_extractor：活动 → 长期记忆候选（task_type=extract_memories）。

输入：当天活动文本
输出：MemoryBatch
失败：模型输出不合 schema → InvalidOutput；handler 可只保留规则候选
边界：到期/去重/继承由 memory_service 处理，节点只抽取候选。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.memory_extractor import PROMPT
from xing.schemas.memory import MemoryBatch

AGENT_NAME = "memory_extractor"
MAX_OUTPUT_TOKENS = 800


class MemoryExtractorState(TypedDict, total=False):
    events: str
    batch: MemoryBatch


async def extract_memory_batch(
    state: MemoryExtractorState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """单节点：只抽取用户明确表达或发生过的长期信息。"""
    chat = runtime.context.model(
        LlmPurpose.EXTRACT,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, MemoryBatch, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke({"events": str(state.get("events") or "")})
    return {"batch": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[
    MemoryExtractorState, GraphContext, MemoryExtractorState, MemoryExtractorState
]:
    graph = StateGraph(MemoryExtractorState, context_schema=GraphContext)
    graph.add_node("extract_memory_batch", extract_memory_batch)
    graph.add_edge(START, "extract_memory_batch")
    graph.add_edge("extract_memory_batch", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = [
    "AGENT_NAME",
    "GRAPH",
    "MemoryExtractorState",
    "build_graph",
    "extract_memory_batch",
]

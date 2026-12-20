"""atom_extractor：正文 → 可复用原子（task_type=extract_atoms）。

输入：标题/来源说明与正文片段
输出：AtomBatch
失败：模型输出不合 schema → InvalidOutput
边界：引文子串机检与入库由业务层完成；节点只做抽取。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.atom_extractor import PROMPT
from xing.schemas.knowledge import AtomBatch

AGENT_NAME = "atom_extractor"
MAX_OUTPUT_TOKENS = 3000


class AtomExtractorState(TypedDict, total=False):
    header: str
    body: str
    batch: AtomBatch


async def extract_atom_batch(
    state: AtomExtractorState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """单节点：按四类原子抽取可复用判断。"""
    chat = runtime.context.model(
        LlmPurpose.EXTRACT,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, AtomBatch, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke(
        {"header": str(state.get("header") or ""), "body": str(state.get("body") or "")}
    )
    return {"batch": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[
    AtomExtractorState, GraphContext, AtomExtractorState, AtomExtractorState
]:
    graph = StateGraph(AtomExtractorState, context_schema=GraphContext)
    graph.add_node("extract_atom_batch", extract_atom_batch)
    graph.add_edge(START, "extract_atom_batch")
    graph.add_edge("extract_atom_batch", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = ["AGENT_NAME", "GRAPH", "AtomExtractorState", "build_graph", "extract_atom_batch"]

"""briefer：把一句目标编译成可编辑简报（task_type=generate_brief）。

输入：目标、内容类型、背景材料、可引用证据与补充指令
输出：BriefDoc
失败：模型输出不合 schema → InvalidOutput；业务层保留幂等复用
边界：证据编号由业务层提供，节点不打开数据库。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.briefer import PROMPT
from xing.schemas.brief import BriefDoc, BriefDocDraft

AGENT_NAME = "briefer"
MAX_OUTPUT_TOKENS = 4000


class BrieferState(TypedDict, total=False):
    goal: str
    content_type: str
    instruction: str
    context: str
    evidence: str
    brief: BriefDoc


async def draft_brief(state: BrieferState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """单节点：把目标与证据合成为可编辑简报。"""
    chat = runtime.context.model(
        LlmPurpose.PLAN,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, BriefDocDraft, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke(
        {
            "goal": str(state.get("goal") or ""),
            "content_type": str(state.get("content_type") or "ARTICLE"),
            "instruction": str(state.get("instruction") or "（无）"),
            "context": str(state.get("context") or "（无背景材料）"),
            "evidence": str(state.get("evidence") or "（无编号证据）"),
        }
    )
    return {"brief": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[BrieferState, GraphContext, BrieferState, BrieferState]:
    graph = StateGraph(BrieferState, context_schema=GraphContext)
    graph.add_node("draft_brief", draft_brief)
    graph.add_edge(START, "draft_brief")
    graph.add_edge("draft_brief", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = ["AGENT_NAME", "GRAPH", "BrieferState", "build_graph", "draft_brief"]

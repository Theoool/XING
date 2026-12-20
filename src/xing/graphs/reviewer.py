"""reviewer：内容审核结构化判定（task_type=review_content）。

输入：已编译的 review pack 文本
输出：ReviewVerdict
失败：模型输出不合 schema → InvalidOutput
边界：标题/篇幅/风格机检与审批记录由业务层追加，节点不做通过决定。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.reviewer import PROMPT
from xing.schemas.review import ReviewVerdict

AGENT_NAME = "reviewer"
MAX_OUTPUT_TOKENS = 1000


class ReviewerState(TypedDict, total=False):
    pack: str
    verdict: ReviewVerdict


async def judge_content(state: ReviewerState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """单节点：从事实、合规、一致性与标题承诺四维判定。"""
    chat = runtime.context.model(
        LlmPurpose.SELF_CHECK,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, ReviewVerdict, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke({"pack": str(state.get("pack") or "")})
    return {"verdict": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[ReviewerState, GraphContext, ReviewerState, ReviewerState]:
    graph = StateGraph(ReviewerState, context_schema=GraphContext)
    graph.add_node("judge_content", judge_content)
    graph.add_edge(START, "judge_content")
    graph.add_edge("judge_content", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = ["AGENT_NAME", "GRAPH", "ReviewerState", "build_graph", "judge_content"]

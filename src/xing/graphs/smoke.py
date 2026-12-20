"""smoke：平台冒烟图（task_type=agent_smoke）。

A5 的竖切用图：一张最小的单节点图，把「task → 图 → 模型 → llm_calls 一行」
整条打通。它不承担业务，所以刻意只有一步 —— 出问题时能分清是平台
（账本/预算/上下文）还是某个业务 Agent 的逻辑。

输入：``{"question": str}``
输出：``{"answer": SmokeAnswer}``（``smoke_answer`` 落 ``agent_runs.output``）
失败：模型两次输出都不合 schema → ``InvalidOutput``（不可重试）；
      预算耗尽 → ``BudgetExceeded`` / ``StepBudgetExceeded``
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel, Field

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.smoke import PROMPT

AGENT_NAME = "smoke"

#: 冒烟图的步数预算：一次模型调用就够，给 4 步是为了留出「重试一次」的余地。
MAX_STEPS = 4


class SmokeAnswer(BaseModel):
    """冒烟图的输出契约。字段说明就是给模型的字段说明（规范 §5.3）。"""

    answer: str = Field(description="对问题的回答，一句话", min_length=1, max_length=500)
    confidence: float = Field(description="对这个回答的把握程度，0 到 1", ge=0, le=1)


class SmokeState(TypedDict, total=False):
    question: str
    answer: SmokeAnswer


async def answer_question(state: SmokeState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """单节点：问一次、拿一份合规的结构化回答。"""
    chat = runtime.context.model(LlmPurpose.SELF_CHECK, prompt=PROMPT)
    llm = structured(chat, SmokeAnswer)
    prompt_value = await PROMPT.ainvoke({"question": str(state.get("question") or "你好")})
    return {"answer": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[SmokeState, GraphContext, SmokeState, SmokeState]:
    graph = StateGraph(SmokeState, context_schema=GraphContext)
    graph.add_node("answer", answer_question)
    graph.add_edge(START, "answer")
    graph.add_edge("answer", END)
    return graph.compile()


SMOKE_GRAPH = build_graph()

__all__ = ["AGENT_NAME", "MAX_STEPS", "SMOKE_GRAPH", "SmokeAnswer", "SmokeState", "build_graph"]

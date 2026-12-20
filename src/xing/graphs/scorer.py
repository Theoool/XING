"""scorer：候选选题打分（task_type=score_topics）。

输入：候选快照与账号定位
输出：TopicScores
失败：模型输出不合 schema → InvalidOutput
边界：趋势分与最终排序由业务层计算，节点只产出两维主观分。
"""

from __future__ import annotations

import json
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.scorer import PROMPT
from xing.schemas.scoring import TopicScores

AGENT_NAME = "scorer"
MAX_OUTPUT_TOKENS = 1800


class ScorerState(TypedDict, total=False):
    candidates: list[dict[str, Any]]
    strategy: dict[str, Any] | None
    scores: TopicScores


def render_inputs(
    candidates: list[dict[str, Any]], strategy: dict[str, Any] | None
) -> dict[str, str]:
    """把候选与战略配置渲染成提示词变量。"""
    strategy_text = json.dumps(strategy, ensure_ascii=False)[:1500] if strategy else "（未提供）"
    lines: list[str] = []
    for index, item in enumerate(candidates, start=1):
        brief = item.get("brief") or {}
        lines.append(
            f"{index}. 标题：{item.get('title', '')}\n"
            f"   角度：{brief.get('angle', '（未提供）')}\n"
            f"   受众：{brief.get('audience', '（未提供）')}\n"
            f"   论点：{brief.get('thesis', '（未提供）')}\n"
            f"   时效：{brief.get('why_now', '（未提供）')}"
        )
    return {"strategy": strategy_text, "candidates": "\n".join(lines)}


async def score_candidates(state: ScorerState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """单节点：按定位与内容潜力给每个候选打两项分。"""
    chat = runtime.context.model(
        LlmPurpose.SELF_CHECK,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, TopicScores, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke(
        render_inputs(list(state.get("candidates") or []), state.get("strategy"))
    )
    return {"scores": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[ScorerState, GraphContext, ScorerState, ScorerState]:
    graph = StateGraph(ScorerState, context_schema=GraphContext)
    graph.add_node("score_candidates", score_candidates)
    graph.add_edge(START, "score_candidates")
    graph.add_edge("score_candidates", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = ["AGENT_NAME", "GRAPH", "ScorerState", "build_graph", "render_inputs", "score_candidates"]

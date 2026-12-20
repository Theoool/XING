"""opinion：候选选题的舆论检测（task_type=check_opinion）。

输入：OpinionSnapshot（立场池 + 候选 + 覆盖统计）
输出：OpinionVerdicts
失败：模型两次输出不合 schema → InvalidOutput（不可重试）
边界：只判舆论是否真实存在，不判事实真假，不读写任何表。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.opinion import PROMPT
from xing.schemas.opinion import (
    OpinionCandidateView,
    OpinionSnapshot,
    OpinionVerdicts,
)

AGENT_NAME = "opinion_checker"
MAX_OUTPUT_TOKENS = 1800
MAX_STANCES_PER_CANDIDATE = 4
CAMP_LABEL = {
    "SUPPORT": "支持",
    "OPPOSE": "反对",
    "CONDITIONAL": "有条件同意",
    "EXPERIENCE": "亲历者",
    "OBSERVER": "旁观分析",
}


class OpinionState(TypedDict, total=False):
    snapshot: dict[str, object]
    verdicts: OpinionVerdicts


def _snapshot_of(state: OpinionState) -> OpinionSnapshot:
    raw = state.get("snapshot")
    if isinstance(raw, OpinionSnapshot):
        return raw
    return OpinionSnapshot.model_validate(raw or {})


def _candidate_text(candidate: OpinionCandidateView, labels: dict[int, str]) -> str:
    cited = [
        labels[index]
        for index in candidate.stance_indexes[:MAX_STANCES_PER_CANDIDATE]
        if index in labels
    ]
    return (
        f"[{candidate.index}] {candidate.title}\n"
        f"    角度：{candidate.angle}\n"
        f"    目标受众：{candidate.audience}\n"
        f"    论点：{candidate.thesis}\n"
        f"    引用立场：{'、'.join(cited) if cited else '（无）'}"
    )


def render_inputs(snapshot: OpinionSnapshot) -> dict[str, str]:
    """把快照渲染成提示词两段变量；纯函数，便于节点单测。"""
    stances = "\n".join(
        f"[{item.index}] {item.label}（{CAMP_LABEL.get(item.camp, item.camp)}）\n"
        f"    主张：{item.claim}\n"
        f"    持有者：{item.audience}"
        for item in snapshot.stances
    )
    labels = {item.index: item.label for item in snapshot.stances}
    candidates = "\n".join(_candidate_text(item, labels) for item in snapshot.candidates)
    return {"stances": stances, "candidates": candidates}


async def judge_opinion(state: OpinionState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """单节点：让模型依据立场池判定候选，结果交给业务层机检合并。"""
    snapshot = _snapshot_of(state)
    chat = runtime.context.model(
        LlmPurpose.SELF_CHECK,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, OpinionVerdicts, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke(render_inputs(snapshot))
    return {"verdicts": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[OpinionState, GraphContext, OpinionState, OpinionState]:
    graph = StateGraph(OpinionState, context_schema=GraphContext)
    graph.add_node("judge_opinion", judge_opinion)
    graph.add_edge(START, "judge_opinion")
    graph.add_edge("judge_opinion", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = [
    "AGENT_NAME",
    "GRAPH",
    "OpinionState",
    "build_graph",
    "judge_opinion",
    "render_inputs",
]

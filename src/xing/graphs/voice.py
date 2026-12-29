"""voice：从修改反馈归纳表达规则（task_type=derive_voice）。

输入：量化风格指标与人类修改对
输出：VoiceRules
失败：模型输出不合 schema → InvalidOutput；handler 可降级为空规则
边界：档案版本与范文向量由 voice_service 写入，节点不读写 ORM。
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.models.runtime import LlmPurpose
from xing.prompts.voice import PROMPT
from xing.schemas.voice import VoiceRules

AGENT_NAME = "voice"
MAX_OUTPUT_TOKENS = 900


class VoiceState(TypedDict, total=False):
    fingerprint: str
    events: str
    samples: str
    rules: VoiceRules


async def induce_voice_rules(
    state: VoiceState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """单节点：读作者原文与修改反馈，归纳可检查的写作规则。"""
    chat = runtime.context.model(
        LlmPurpose.GENERATE,
        prompt=PROMPT,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    llm = structured(chat, VoiceRules, prompt=PROMPT)
    prompt_value = await PROMPT.ainvoke(
        {
            "samples": str(state.get("samples") or "（无原文片段）"),
            "fingerprint": str(state.get("fingerprint") or "（无）"),
            "events": str(state.get("events") or "（无）"),
        }
    )
    return {"rules": await llm.ainvoke(prompt_value)}


def build_graph() -> CompiledStateGraph[VoiceState, GraphContext, VoiceState, VoiceState]:
    graph = StateGraph(VoiceState, context_schema=GraphContext)
    graph.add_node("induce_voice_rules", induce_voice_rules)
    graph.add_edge(START, "induce_voice_rules")
    graph.add_edge("induce_voice_rules", END)
    return graph.compile()


GRAPH = build_graph()

__all__ = ["AGENT_NAME", "GRAPH", "VoiceState", "build_graph", "induce_voice_rules"]

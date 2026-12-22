"""content_ask：内容资产问答（``services/ask_service.py``）。

单节点图：检索与引用拼好的 prompt → 模型回答。流式时节点用 ``chat.llm.astream``
逐块 ``stream_writer({"type": "delta"})``，由 ``graphs/runtime.stream_graph`` 翻成
``RunEvent(delta)``；``invoke_graph``（非流式）时 stream_writer 是空操作，
直接返回完整 ``answer``。

边界：检索 / 引用 / 落库都在 service；节点只做「给 prompt → 拿回答」。
"""

from __future__ import annotations

import contextlib
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.models.runtime import LlmPurpose
from xing.prompts.ask import PROMPT

AGENT_NAME = "content_ask"
MAX_OUTPUT_TOKENS = 1200


class ContentAskState(TypedDict, total=False):
    prompt: str
    answer: str


async def answer_question(
    state: ContentAskState, runtime: Runtime[GraphContext]
) -> dict[str, object]:
    """一次问答：逐块写 ``stream_writer``（如有），并汇总完整回答。"""
    chat = runtime.context.model(
        LlmPurpose.GENERATE, max_output_tokens=MAX_OUTPUT_TOKENS, prompt=PROMPT
    )
    prompt_value = await PROMPT.ainvoke({"prompt": str(state.get("prompt") or "")})
    parts: list[str] = []
    async for chunk in chat.llm.astream(prompt_value, config=chat.config()):
        content = chunk.content
        text = content if isinstance(content, str) else str(content)
        if not text:
            continue
        parts.append(text)
        with contextlib.suppress(Exception):
            runtime.stream_writer({"type": "delta", "text": text})
    return {"answer": "".join(parts).strip()}


def build() -> CompiledStateGraph[
    ContentAskState, GraphContext, ContentAskState, ContentAskState
]:
    graph: StateGraph[ContentAskState, GraphContext, ContentAskState, ContentAskState] = (
        StateGraph(ContentAskState, context_schema=GraphContext)
    )
    graph.add_node("answer", answer_question)
    graph.add_edge(START, "answer")
    graph.add_edge("answer", END)
    return graph.compile()


GRAPH = build()

__all__ = ["AGENT_NAME", "GRAPH", "ContentAskState", "answer_question", "build"]

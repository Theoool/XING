"""chat：写作会话里的一句聊天（``services/conversation_service.py::_chat_reply``）。

单节点图：``compose.compose_chat(history)`` 拼好的 system / prompt → 模型回答。
流式路径同 content_ask：节点 ``astream`` 逐块写 ``stream_writer({"type": "delta"})``。
"""

from __future__ import annotations

import contextlib
from typing import TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.models.runtime import LlmPurpose

AGENT_NAME = "chat"
MAX_OUTPUT_TOKENS = 1200


class ChatState(TypedDict, total=False):
    system: str
    prompt: str
    answer: str


async def reply(state: ChatState, runtime: Runtime[GraphContext]) -> dict[str, object]:
    """一次对话回答：system + 单条 user 消息，逐块写流并按顺序拼回全文。"""
    chat = runtime.context.model(LlmPurpose.GENERATE, max_output_tokens=MAX_OUTPUT_TOKENS)
    messages = [
        SystemMessage(content=str(state.get("system") or "")),
        HumanMessage(content=str(state.get("prompt") or "")),
    ]
    parts: list[str] = []
    async for chunk in chat.llm.astream(messages, config=chat.config()):
        content = chunk.content
        text = content if isinstance(content, str) else str(content)
        if not text:
            continue
        parts.append(text)
        with contextlib.suppress(Exception):
            runtime.stream_writer({"type": "delta", "text": text})
    return {"answer": "".join(parts).strip()}


def build() -> CompiledStateGraph[ChatState, GraphContext, ChatState, ChatState]:
    graph: StateGraph[ChatState, GraphContext, ChatState, ChatState] = StateGraph(
        ChatState, context_schema=GraphContext
    )
    graph.add_node("reply", reply)
    graph.add_edge(START, "reply")
    graph.add_edge("reply", END)
    return graph.compile()


GRAPH = build()

__all__ = ["AGENT_NAME", "GRAPH", "ChatState", "build", "reply"]

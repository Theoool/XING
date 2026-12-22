"""图测试的模型接缝：用脚本化的 ``StubChatModel`` 替掉 ``xing.graphs.state.chat_model``。

``invoke_graph`` 里所有节点都通过 ``GraphContext.model()`` 拿模型，而它最终调用
``xing.graphs.state.chat_model``。因此测试只需要替换这一个符号，就能在不碰数据库、
不联网的前提下决定每次调用的返回值 —— 包括 tool-call 结构化输出与纯文本两条路径。

两种用法：

- :func:`patch_graph_model`：直接给一个 ``responder(request)``，按提示词/ schema 返回
  ``dict`` / Pydantic 模型 / JSON 字符串（坏输出可用来验重试）。
- :func:`patch_legacy_recipe_model`：把旧的 ``LlmResponse`` 假模型包成 responder，
  迁移期的 recipe 测试可以少改一大片。

``responder`` 可以是同步或异步函数；返回值语义：

- ``dict`` / Pydantic 模型 → tool-call 的 args（或 JSON 模式的 payload）
- ``str`` → 原样作为文本回复；tool-call 路径会尝试 ``json.loads``，解析失败按坏输出处理
- ``None`` → 按 JSON Schema 合成一份合法占位数据
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import BaseModel

from xing.llm.factory import ChatModel
from xing.llm.stub import StubChatModel, synthesize

Responder = Callable[["ModelRequest"], Any | Awaitable[Any]]


@dataclass(frozen=True)
class ModelRequest:
    """一次模型调用里 responder 能看到的全部业务上下文。"""

    messages: tuple[BaseMessage, ...]
    system: str
    prompt: str
    schema: dict[str, Any] | None
    tool_name: str | None

    @property
    def text(self) -> str:
        """system + prompt 的拼接，方便按 ``RECIPE:`` / 业务标记路由假输出。"""
        return f"{self.system}\n{self.prompt}"


def _message_text(message: BaseMessage | None) -> str:
    if message is None:
        return ""
    content = message.content
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False)


def _last_text(messages: list[BaseMessage], kind: str) -> str:
    for message in reversed(messages):
        if message.type == kind:
            return _message_text(message)
    return ""


def _usage(message: AIMessage, messages: list[BaseMessage]) -> AIMessage:
    prompt_chars = sum(len(_message_text(item)) for item in messages)
    input_tokens = max(1, prompt_chars // 4)
    output_tokens = max(1, len(_message_text(message)) // 4)
    return message.model_copy(
        update={
            "usage_metadata": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": input_tokens + output_tokens,
            }
        }
    )


def _result(message: AIMessage, messages: list[BaseMessage]) -> ChatResult:
    message = _usage(message, messages)
    input_tokens = int((message.usage_metadata or {}).get("input_tokens") or 0)
    output_tokens = int((message.usage_metadata or {}).get("output_tokens") or 0)
    return ChatResult(
        generations=[ChatGeneration(message=message)],
        llm_output={
            "token_usage": {
                "prompt_tokens": input_tokens,
                "completion_tokens": output_tokens,
                "total_tokens": input_tokens + output_tokens,
            },
            "model_name": "stub-1",
        },
    )


def _tool_of(tools: Any) -> tuple[str, dict[str, Any]]:
    first = tools[0] if tools else {}
    fn = first.get("function", first) if isinstance(first, dict) else {}
    return str(fn.get("name") or "structured_output"), dict(fn.get("parameters") or {})


class RespondingChatModel(StubChatModel):
    """``StubChatModel`` + 一个按请求决定输出的 responder。"""

    responder: Any = None

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        tools = kwargs.get("tools")
        json_schema = kwargs.get("json_schema")
        tool_name: str | None = None
        schema: dict[str, Any] | None = None
        if tools:
            tool_name, schema = _tool_of(tools)
        elif isinstance(json_schema, dict):
            schema = dict(json_schema)
        prompt = _last_text(messages, "human")
        if not prompt and messages:
            prompt = _message_text(messages[-1])
        request = ModelRequest(
            messages=tuple(messages),
            system=_last_text(messages, "system"),
            prompt=prompt,
            schema=schema,
            tool_name=tool_name,
        )
        value = self.responder(request) if self.responder is not None else None
        if inspect.isawaitable(value):
            value = await value

        if tools:
            # 工具循环已经拿到结果：收尾成文本，保证 agent↔tools 在两步内收敛。
            if any(item.type == "tool" for item in messages):
                return _result(AIMessage(content=self._reply_text(messages)), messages)
            if value is None:
                args: Any = synthesize(schema or {}, (schema or {}).get("$defs") or {})
            elif isinstance(value, BaseModel):
                args = value.model_dump(mode="json")
            elif isinstance(value, Mapping):
                args = dict(value)
            elif isinstance(value, str):
                try:
                    args = json.loads(value)
                except json.JSONDecodeError:
                    # 「模型给了一份不合 schema 的 args」正是重试路径要测的。
                    args = {}
            else:
                args = {}
            message = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": tool_name or "structured_output",
                        "args": args if isinstance(args, dict) else {},
                        "id": f"stub_{uuid4().hex[:12]}",
                        "type": "tool_call",
                    }
                ],
            )
            return _result(message, messages)

        if isinstance(json_schema, dict):
            if value is None:
                payload = synthesize(json_schema, json_schema.get("$defs") or {})
                text = json.dumps(payload, ensure_ascii=False)
            elif isinstance(value, BaseModel):
                text = json.dumps(value.model_dump(mode="json"), ensure_ascii=False)
            elif isinstance(value, Mapping):
                text = json.dumps(dict(value), ensure_ascii=False)
            else:
                text = str(value)
            return _result(AIMessage(content=text), messages)

        if value is None:
            text = self._reply_text(messages)
        elif isinstance(value, str):
            text = value
        elif isinstance(value, BaseModel):
            text = json.dumps(value.model_dump(mode="json"), ensure_ascii=False)
        elif isinstance(value, Mapping):
            text = json.dumps(dict(value), ensure_ascii=False)
        else:
            text = str(value)
        return _result(AIMessage(content=text), messages)


def _fake_chat_model(
    responder: Responder,
) -> Callable[..., ChatModel]:
    def factory(
        spec: Any = None,
        *,
        purpose: str,
        escalate: int = 0,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> ChatModel:
        return ChatModel(
            llm=RespondingChatModel(
                model_name="stub-1",
                temperature=temperature,
                max_tokens=max_output_tokens,
                responder=responder,
            ),
            purpose=purpose,
            provider="stub",
            model="stub-1",
            price=None,
            billing_mode="PLATFORM",
        )

    return factory


def patch_graph_model(monkeypatch: Any, responder: Responder) -> None:
    """把图里唯一的模型入口换成脚本化 stub。"""
    monkeypatch.setattr("xing.graphs.state.chat_model", _fake_chat_model(responder))


def patch_direct_model(monkeypatch: Any, responder: Responder) -> None:
    """把非图路径（``xing.llm.direct``）的模型工厂换成脚本化 stub。"""
    monkeypatch.setattr("xing.llm.direct.chat_model", _fake_chat_model(responder))


def _unwrap(value: Any) -> Any:
    """旧假模型返回 ``LlmResponse`` / ``TaskResponse`` 时取它的文本。"""
    if isinstance(value, (str, Mapping, BaseModel)) or value is None:
        return value
    text = getattr(value, "text", None)
    return text if isinstance(text, str) else value


def patch_legacy_recipe_model(monkeypatch: Any, fake: Callable[..., Any]) -> None:
    """把 ``(*args, prompt=..., system=...) -> LlmResponse`` 的旧假模型接到图上。"""

    async def responder(request: ModelRequest) -> Any:
        result = fake(
            uuid4(),
            purpose="generate",
            step_no=1,
            system=request.system,
            prompt=request.prompt,
            max_output_tokens=None,
            temperature=None,
        )
        if inspect.isawaitable(result):
            result = await result
        return _unwrap(result)

    patch_graph_model(monkeypatch, responder)


__all__ = [
    "ModelRequest",
    "Responder",
    "RespondingChatModel",
    "patch_direct_model",
    "patch_graph_model",
    "patch_legacy_recipe_model",
]

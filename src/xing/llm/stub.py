"""离线确定性 ChatModel：没有 API key 也能把「图 → 模型 → 账本」整条跑通。

它是 ``xing/llm/factory.py`` 的 stub 分支产物（``provider == "stub"``），
与 ``llm/embedding.py`` 的 ``StubEmbedder`` **不是**同一个东西：后者只做向量化，
这个返回 LangChain ``AIMessage``，所以
``with_structured_output`` / ``bind_tools`` / callback 这套框架能力都能测到。

确定性来自两处：

- 文本回复不回显随机内容，只取最后一条 human 消息的前 60 字；
- 结构化输出的字段值由 JSON Schema 合成（枚举取第一个、数组补到 minItems、
  有上下界的数字取中点），所以同一张 schema 永远得到同一份 payload。

``script`` 用来脚本化「第一次坏输出、第二次修好」：按顺序弹出，弹完回到默认。
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import BaseModel, Field


def _message_text(message: BaseMessage | None) -> str:
    if message is None:
        return ""
    content = message.content
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False)


def _resolve(node: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        target = defs.get(ref.rsplit("/", 1)[-1])
        if isinstance(target, dict):
            merged = dict(target)
            merged.update({key: value for key, value in node.items() if key != "$ref"})
            return merged
    return node


def _string_value(node: dict[str, Any]) -> str:
    fmt = node.get("format")
    if fmt == "date-time":
        return "2026-01-01T00:00:00Z"
    if fmt == "date":
        return "2026-01-01"
    min_len = node.get("minLength")
    text = "stub"
    if isinstance(min_len, int):
        while len(text) < min_len:
            text += "x"
    max_len = node.get("maxLength")
    if isinstance(max_len, int) and max_len >= 0:
        text = text[:max_len]
    return text


def _number_value(node: dict[str, Any]) -> float:
    low = node.get("minimum")
    high = node.get("maximum")
    exclusive_low = node.get("exclusiveMinimum")
    if low is None and isinstance(exclusive_low, (int, float)):
        low = exclusive_low + 1
    if isinstance(low, (int, float)) and isinstance(high, (int, float)):
        return (low + high) / 2
    if isinstance(low, (int, float)):
        return low
    if isinstance(high, (int, float)):
        return high
    return 0.5


def synthesize(node: Any, defs: dict[str, Any], *, required: bool = True) -> Any:
    """按 JSON Schema 合成一份**合法**的占位数据（stub 专用，不是业务逻辑）。"""
    if not isinstance(node, dict):
        return None
    node = _resolve(node, defs)
    if "const" in node:
        return node["const"]
    enum = node.get("enum")
    if isinstance(enum, list) and enum:
        return enum[0]
    variants = node.get("anyOf") or node.get("oneOf")
    if isinstance(variants, list) and variants:
        non_null = [
            item
            for item in variants
            if item != {"type": "null"}
            and not (isinstance(item, dict) and item.get("type") == "null")
        ]
        if not required and len(non_null) < len(variants):
            return None
        return synthesize(non_null[0] if non_null else variants[0], defs, required=required)
    kind = node.get("type")
    if isinstance(kind, list):
        kinds = [item for item in kind if item != "null"]
        kind = kinds[0] if kinds else "null"
    if kind == "string":
        return _string_value(node)
    if kind == "integer":
        return int(_number_value(node))
    if kind == "number":
        return float(_number_value(node))
    if kind == "boolean":
        return True
    if kind == "array":
        items = node.get("items") or {}
        count = node.get("minItems")
        # 与旧 ``fill`` 的「列表给 3 个元素」保持一致：没有 minItems 时给 3 个，
        # 让依赖「至少三条结构」的离线链路不至于合成一个空壳。
        count = max(int(count), 1) if isinstance(count, int) else 3
        max_items = node.get("maxItems")
        if isinstance(max_items, int):
            count = min(count, max_items)
        return [synthesize(items, defs) for _ in range(count)] if items else []
    if kind == "object":
        props = node.get("properties") or {}
        need = set(node.get("required") or ())
        return {name: synthesize(sub, defs, required=name in need) for name, sub in props.items()}
    return None


def _parse_tool_call(schema: type[BaseModel], include_raw: bool) -> Runnable[Any, Any]:
    async def parse(message: AIMessage) -> Any:
        calls = getattr(message, "tool_calls", None) or []
        if not calls:
            raise OutputParserException(f"stub 没有产出 tool call（{schema.__name__}）")
        parsed = schema.model_validate(calls[0].get("args") or {})
        if include_raw:
            return {"raw": message, "parsed": parsed, "parsing_error": None}
        return parsed

    return RunnableLambda(parse)


def _parse_json_text(schema: type[BaseModel], include_raw: bool) -> Runnable[Any, Any]:
    async def parse(message: AIMessage) -> Any:
        parsed = schema.model_validate(json.loads(_message_text(message)))
        if include_raw:
            return {"raw": message, "parsed": parsed, "parsing_error": None}
        return parsed

    return RunnableLambda(parse)


class StubChatModel(BaseChatModel):
    """确定性、不联网的 ``BaseChatModel``（离线冒烟 + 图测试）。"""

    model_name: str = "stub-1"
    temperature: float | None = None
    max_tokens: int | None = None
    #: 脚本化回复：按顺序弹出。结构化调用时当作 tool-call 的 args JSON。
    script: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "xing-stub"

    def bind_tools(
        self,
        tools: Any,
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[Any, Any]:
        return self.bind(tools=list(tools), tool_choice=tool_choice, **kwargs)

    def with_structured_output(
        self,
        schema: Any = None,
        *,
        method: str = "json_schema",
        include_raw: bool = False,
        **kwargs: Any,
    ) -> Runnable[Any, Any]:
        if not isinstance(schema, type) or not issubclass(schema, BaseModel):
            raise TypeError("StubChatModel 只接受 Pydantic 模型作为结构化输出 schema")
        if method == "json_mode":
            return self.bind(json_schema=_parameters_of(schema)) | _parse_json_text(
                schema, include_raw
            )
        tool = convert_to_openai_tool(schema)
        name = str(tool["function"]["name"])
        return self.bind_tools([tool], tool_choice=name) | _parse_tool_call(schema, include_raw)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        tools = kwargs.get("tools")
        json_schema = kwargs.get("json_schema")
        if tools:
            # 已经看过工具结果就收尾（直接给文本），否则调第一个工具：
            # 这样 stub 下的 agent↔tools 循环一定在两步内收敛，测试可断言。
            seen_result = any(item.type == "tool" for item in messages)
            message = (
                AIMessage(content=self._reply_text(messages))
                if seen_result
                else self._tool_message(tools)
            )
        elif isinstance(json_schema, dict):
            payload = synthesize(json_schema, json_schema.get("$defs") or {})
            message = AIMessage(content=json.dumps(payload, ensure_ascii=False))
        else:
            message = AIMessage(content=self._reply_text(messages))
        prompt_chars = sum(len(_message_text(item)) for item in messages)
        input_tokens = max(1, prompt_chars // 4)
        output_tokens = max(1, len(_message_text(message)) // 4)
        message = message.model_copy(
            update={
                "usage_metadata": {
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                }
            }
        )
        return ChatResult(
            generations=[ChatGeneration(message=message)],
            llm_output={
                "token_usage": {
                    "prompt_tokens": input_tokens,
                    "completion_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                },
                "model_name": self.model_name,
            },
        )

    def _reply_text(self, messages: list[BaseMessage]) -> str:
        if self.script:
            return self.script.pop(0)
        last = next(
            (item for item in reversed(messages) if item.type == "human"),
            messages[-1] if messages else None,
        )
        return f"stub:{_message_text(last)[:60]}"

    def _tool_message(self, tools: list[Any]) -> AIMessage:
        first = tools[0] if tools else {}
        fn = first.get("function", first) if isinstance(first, dict) else {}
        name = str(fn.get("name") or "structured_output")
        params = fn.get("parameters") or {}
        args: Any = synthesize(params, params.get("$defs") or {})
        if self.script:
            # 脚本里的一条就是这次 tool call 的 args（JSON）。解析不出来就当空对象 ——
            # 「模型给了一份不合 schema 的 args」正是重试/InvalidOutput 要测的路径。
            try:
                args = json.loads(self.script.pop(0))
            except json.JSONDecodeError:
                args = {}
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "name": name,
                    "args": args if isinstance(args, dict) else {},
                    "id": f"stub_{uuid4().hex[:12]}",
                    "type": "tool_call",
                }
            ],
        )


def _parameters_of(schema: type[BaseModel]) -> dict[str, Any]:
    """``model_json_schema()`` 的 parameters 形态（与 tool 定义里的一致）。"""
    return dict(convert_to_openai_tool(schema)["function"]["parameters"])


__all__ = ["StubChatModel", "synthesize"]

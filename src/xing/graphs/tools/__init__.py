"""图里的工具目录：把 ``ToolSpec`` 适配成 LangChain 结构化工具（规范 §7）。

图不直接 import ``xing.agents.tools``（那是冻结中的旧实现，G1 会删）。它只认
这里的 :class:`ToolBridge` 协议：谁提供 ``specs`` 与 ``execute`` 由 service 层
注入（见 ``xing/services/agent_tool_bridge.py``）。这样：

- 图里的模型调用能 ``bind_tools`` 原生 tool calling（形状来自 ``args_schema``）；
- 工具执行仍然走 ``tool_calls`` 审计 + 截断 + 异常回喂（旧 ``execute_tool`` 那套）；
- G1 删旧注册表时，只需要换一个实现 ``ToolBridge`` 的类，图一行不改。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field, create_model

#: JSON Schema 的标量类型 → Python 类型
_SCALARS: dict[str, Any] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
}


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """一个工具的形状：名字、描述、副作用、入参 JSON Schema。"""

    name: str
    description: str
    side_effect: str
    input_schema: dict[str, Any]


class ToolBridge(Protocol):
    """图的 tools 节点唯一依赖的接口。"""

    def specs(self, *, allow_write: bool) -> Sequence[ToolSpec]:
        """这次允许模型看到的工具（``allow_write=False`` 时只有只读工具）。"""
        ...

    async def execute(self, context: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """执行一次工具调用，返回 ``{ok, data, citations, coverage, gaps, ...}``。"""
        ...


def _field_type(prop: dict[str, Any]) -> Any:
    enum = prop.get("enum")
    if isinstance(enum, list) and enum:
        return Literal[tuple(enum)]
    kind = prop.get("type")
    if kind == "array":
        return list[Any]
    if kind == "object":
        return dict[str, Any]
    return _SCALARS.get(str(kind), Any)


def args_model(tool_name: str, schema: dict[str, Any]) -> type[BaseModel]:
    """由工具声明的 JSON Schema 生成 Pydantic ``args_schema``。

    工具入参本来就只能来自这张 schema（旧注册表里是它的唯一来源），
    手抄一遍等于制造第二个真相源：改了一处另一处漂。
    """
    props = schema.get("properties") or {}
    required = set(schema.get("required") or ())
    fields: dict[str, Any] = {}
    for key, prop in props.items():
        prop = prop if isinstance(prop, dict) else {}
        annotation = _field_type(prop)
        description = prop.get("description")
        if key in required:
            fields[key] = (annotation, Field(..., description=description))
        else:
            fields[key] = (annotation | None, Field(None, description=description))
    model_name = "".join(part.capitalize() for part in tool_name.replace(".", "_").split("_"))
    return create_model(f"{model_name}Args", **fields)


async def _direct_call_forbidden(**_: Any) -> str:
    raise RuntimeError("图里的工具由 tools 节点经 ToolBridge 执行，不直接 invoke")


def to_langchain_tool(spec: ToolSpec) -> BaseTool:
    """把 ``ToolSpec`` 变成可 ``bind_tools`` 的 ``StructuredTool``。"""
    return StructuredTool.from_function(
        coroutine=_direct_call_forbidden,
        name=spec.name,
        description=spec.description,
        args_schema=args_model(spec.name, spec.input_schema),
    )


def tools_for(bridge: ToolBridge | None, *, allow_write: bool) -> list[BaseTool]:
    """这次给模型看的工具列表。没有桥就是空（纯对话，不绑工具）。"""
    if bridge is None:
        return []
    return [to_langchain_tool(spec) for spec in bridge.specs(allow_write=allow_write)]


__all__ = ["ToolBridge", "ToolSpec", "args_model", "to_langchain_tool", "tools_for"]

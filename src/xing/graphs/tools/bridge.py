"""把注册表里的内置工具适配成 :class:`ToolBridge`（默认实现）。

16 个工具的实现就在同目录的 ``read_tools.py`` / ``write_tools.py``，用
``@agent_tool`` 注册进 ``xing.graphs.tools.registry``。这里做三件事：
拿形状（``specs``）、按租户上下文执行（``execute``）、原样返回
``{ok, data, citations, coverage, gaps, truncated}``。

每次调用放进独立短事务：审计行（``tool_calls``）、截断、异常回喂都在
``execute_tool`` 里。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from xing.graphs.tools import ToolSpec
from xing.graphs.tools.registry import AgentToolContext, execute_tool, list_tools


class RegistryToolBridge:
    """把一次工具调用放进独立短事务：审计行、截断、异常回喂都在 ``execute_tool`` 里。"""

    def specs(self, *, allow_write: bool) -> Sequence[ToolSpec]:
        return [
            ToolSpec(
                name=spec.name,
                description=spec.description,
                side_effect=spec.side_effect,
                input_schema=spec.input_schema,
            )
            for spec in list_tools(allow_write=allow_write)
        ]

    async def execute(self, context: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
        user_id = getattr(context, "user_id", None)
        if user_id is None:
            return {
                "ok": False,
                "data": {"error": "缺少发起人，无法执行工具"},
                "citations": [],
                "coverage": "none",
                "gaps": ["缺少用户上下文"],
                "truncated": False,
            }
        async with context.session() as session:
            tool_ctx = AgentToolContext(
                session=session,
                workspace_id=context.workspace_id,
                user_id=user_id,
                run_id=context.run_id,
                conversation_id=getattr(context, "conversation_id", None),
            )
            result = await execute_tool(tool_ctx, name, args)
            await session.flush()
        return result.to_dict()


__all__ = ["RegistryToolBridge"]

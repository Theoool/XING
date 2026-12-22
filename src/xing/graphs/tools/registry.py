"""Agent tool registry, execution and audit."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

import structlog
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.models.capability import ToolCall, ToolCallStatus

log = structlog.get_logger(__name__)

MAX_RESULT_CHARS = 8000


@dataclass(frozen=True)
class AgentToolContext:
    session: AsyncSession
    workspace_id: UUID
    user_id: UUID
    run_id: UUID
    conversation_id: UUID | None = None


@dataclass(frozen=True)
class AgentToolSpec:
    name: str
    description: str
    side_effect: Literal["read", "write"]
    input_schema: dict[str, Any]
    handler: Callable[[AgentToolContext, dict[str, Any]], Awaitable[ToolResult]]


@dataclass
class ToolResult:
    ok: bool
    data: Any
    citations: list[dict[str, str]] = field(default_factory=list)
    coverage: Literal["full", "partial", "none"] = "full"
    gaps: list[str] = field(default_factory=list)
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "data": self.data,
            "citations": self.citations,
            "coverage": self.coverage,
            "gaps": self.gaps,
            "truncated": self.truncated,
        }


ToolHandlerFn = Callable[[AgentToolContext, dict[str, Any]], Awaitable[ToolResult]]

_REGISTRY: dict[str, AgentToolSpec] = {}


def agent_tool(
    name: str,
    *,
    description: str,
    side_effect: Literal["read", "write"] = "read",
    input_schema: dict[str, Any] | None = None,
) -> Callable[[ToolHandlerFn], ToolHandlerFn]:
    def decorate(fn):
        if name in _REGISTRY:
            raise RuntimeError(f"agent tool 已注册: {name}")
        _REGISTRY[name] = AgentToolSpec(
            name=name,
            description=description,
            side_effect=side_effect,
            input_schema=input_schema or {"type": "object", "properties": {}},
            handler=fn,
        )
        return fn

    return decorate


def get_tool(name: str) -> AgentToolSpec | None:
    return _REGISTRY.get(name)


def list_tools(*, allow_write: bool = False) -> list[AgentToolSpec]:
    specs = sorted(_REGISTRY.values(), key=lambda spec: spec.name)
    return [spec for spec in specs if allow_write or spec.side_effect == "read"]


def _truncate(value: Any) -> tuple[Any, bool]:
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= MAX_RESULT_CHARS:
        return value, False
    return {"preview": text[:MAX_RESULT_CHARS], "note": "result truncated"}, True


async def execute_tool(ctx: AgentToolContext, tool_name: str, args: dict[str, Any]) -> ToolResult:
    spec = _REGISTRY.get(tool_name)
    if spec is None:
        return ToolResult(
            ok=False,
            data={"error": f"unknown tool: {tool_name}"},
            coverage="none",
            gaps=["unknown tool"],
        )

    started = time.perf_counter()
    with bind_worker_tenant(workspace_id=ctx.workspace_id, user_id=ctx.user_id):
        async with WorkerSession() as audit:
            call = ToolCall(
                workspace_id=ctx.workspace_id,
                run_id=ctx.run_id,
                recipe_run_id=None,
                tool_id=None,
                tool_key=tool_name,
                tool_version=1,
                status=ToolCallStatus.RUNNING,
                input=args,
            )
            audit.add(call)
            await audit.flush()
            call_id = call.id
            await audit.flush()

        try:
            result = await spec.handler(ctx, args)
        except Exception as exc:  # noqa: BLE001 - tool errors go back to the model
            latency_ms = int((time.perf_counter() - started) * 1000)
            async with WorkerSession() as audit:
                await audit.execute(
                    update(ToolCall)
                    .where(ToolCall.id == call_id)
                    .values(
                        status=ToolCallStatus.FAILED,
                        error={"code": type(exc).__name__, "message": str(exc)[:2000]},
                        latency_ms=latency_ms,
                    )
                )
                await audit.flush()
            log.warning("agent.tool_failed", tool=tool_name, error=str(exc))
            return ToolResult(
                ok=False,
                # 技术原文只进日志与 tool_calls 审计行，**不进**回喂给模型的字段：
                # 模型会极其诚实地把「404 Model not exist」抄进回答正文，
                # 用户看到的就是「系统坏了」。它需要知道的是「这条路暂时不通」。
                data={"error": "该数据源暂时不可用"},
                coverage="none",
                gaps=[f"{tool_name} 暂时不可用，可以换一种方式回答或说明拿不到"],
            )

        data, truncated = _truncate(result.data)
        result.data = data
        result.truncated = result.truncated or truncated
        latency_ms = int((time.perf_counter() - started) * 1000)
        async with WorkerSession() as audit:
            await audit.execute(
                update(ToolCall)
                .where(ToolCall.id == call_id)
                .values(
                    status=ToolCallStatus.SUCCEEDED,
                    output=result.to_dict(),
                    latency_ms=latency_ms,
                )
            )
            await audit.flush()
        return result


__all__ = [
    "AgentToolContext",
    "AgentToolSpec",
    "ToolResult",
    "agent_tool",
    "execute_tool",
    "get_tool",
    "list_tools",
]

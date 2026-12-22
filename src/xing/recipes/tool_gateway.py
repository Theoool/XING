"""Whitelisted Tool execution with schema, timeout and call audit."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import or_, select, update

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.models.capability import Tool, ToolCall, ToolCallStatus, ToolVersion
from xing.recipes.schema import SchemaError, validate
from xing.recipes.tool_handlers import get_tool_handler

log = structlog.get_logger(__name__)


class ToolError(NonRetryableError):
    code = "TOOL_ERROR"


class ToolDenied(ToolError):
    code = "TOOL_NOT_ALLOWED"


class ToolNotFound(ToolError):
    code = "TOOL_NOT_FOUND"


class ToolInputInvalid(ToolError):
    code = "TOOL_INPUT_INVALID"


class ToolExecutionFailed(ToolError):
    code = "TOOL_EXECUTION_FAILED"


def _visible(workspace_id: UUID) -> Any:
    return or_(Tool.workspace_id.is_(None), Tool.workspace_id == workspace_id)


async def call_tool(
    *,
    workspace_id: UUID,
    run_id: UUID,
    recipe_run_id: UUID,
    tool_key: str,
    payload: dict[str, Any],
    allowlist: list[str] | tuple[str, ...],
    version: int | None = None,
) -> dict[str, Any]:
    """Execute one Tool if it is explicitly allowed by the Recipe version.

    The allowlist check happens before the database lookup so a caller cannot
    use error differences to probe which Tools exist. The call row is inserted
    before execution; failures are part of the audit, not discarded.
    """
    if tool_key not in allowlist:
        raise ToolDenied(f"配方未授权调用 Tool: {tool_key}")

    with bind_worker_tenant(workspace_id=workspace_id):
        async with WorkerSession() as session:
            stmt = (
                select(Tool, ToolVersion)
                .join(ToolVersion, ToolVersion.tool_id == Tool.id)
                .where(
                    Tool.key == tool_key,
                    Tool.status == "ACTIVE",
                    _visible(workspace_id),
                    ToolVersion.version == (version or Tool.current_version),
                )
            )
            row = (await session.execute(stmt)).one_or_none()
            if row is None:
                raise ToolNotFound(f"Tool 不存在或不可用: {tool_key}")
            tool, tool_version = row

            try:
                validate(payload, tool_version.input_schema)
            except SchemaError as exc:
                raise ToolInputInvalid(str(exc)) from exc

            handler = get_tool_handler(tool_version.handler_key)
            if handler is None:
                raise ToolNotFound(f"Tool handler 未注册: {tool_version.handler_key}")

            call = ToolCall(
                workspace_id=workspace_id,
                run_id=run_id,
                recipe_run_id=recipe_run_id,
                tool_id=tool.id,
                tool_version=tool_version.version,
                status=ToolCallStatus.RUNNING,
                input=payload,
            )
            session.add(call)
            await session.flush()
            call_id = call.id
            await session.flush()

        started = time.perf_counter()
        try:
            output = await asyncio.wait_for(
                handler(workspace_id, payload),
                timeout=tool_version.timeout_ms / 1000,
            )
            validate(output, tool_version.output_schema)
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            error = {"code": type(exc).__name__, "message": str(exc)[:2000]}
            async with WorkerSession() as session:
                await session.execute(
                    update(ToolCall)
                    .where(ToolCall.id == call_id)
                    .values(
                        status=ToolCallStatus.FAILED,
                        error=error,
                        latency_ms=latency_ms,
                    )
                )
                await session.flush()
            log.warning(
                "tool.call_failed",
                tool=tool_key,
                version=tool_version.version,
                error=str(exc)[:300],
            )
            raise ToolExecutionFailed(f"Tool {tool_key} 执行失败: {exc}") from exc

        latency_ms = int((time.perf_counter() - started) * 1000)
        async with WorkerSession() as session:
            await session.execute(
                update(ToolCall)
                .where(ToolCall.id == call_id)
                .values(
                    status=ToolCallStatus.SUCCEEDED,
                    output=output,
                    latency_ms=latency_ms,
                )
            )
            await session.flush()

        return output


__all__ = [
    "ToolDenied",
    "ToolError",
    "ToolExecutionFailed",
    "ToolInputInvalid",
    "ToolNotFound",
    "call_tool",
]

"""图执行器：``invoke_graph``（规范 §10 / §9 / §13）。

handler 只写三行：取输入 → ``invoke_graph`` → 用 service 落结果。所有横切
关注点都在这里，一次做齐：

1. **解析模型**（BYOK 优先，短事务）
2. **开 ``agent_runs``**（唯一审计起点）
3. **绑租户 contextvar**（``xing_worker_scoped`` + RLS 上下文）
4. **挂 ``LedgerCallback``**（每次模型调用一行 ``llm_calls``）
5. **填 LangSmith config**（``run_name`` / ``tags`` / ``metadata``）
6. **``recursion_limit`` = 步数预算 + 余量**（循环一定停得下来）
7. **收尾**：成功 ``finish_run``，异常 ``fail_run``，contextvar 一定 reset
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from pydantic import BaseModel

from xing.core.config import settings
from xing.db.worker import WorkerSession, reset_worker_tenant, set_worker_tenant
from xing.graphs.events import RunEvent
from xing.graphs.state import GraphContext, GraphTask, reset_context, set_context
from xing.llm.factory import resolve_model
from xing.llm.ledger import LedgerCallback, RunSpec, close_run_safely, finish_run, open_run
from xing.llm.observability import configure_langsmith, trace_metadata, trace_tags
from xing.models.runtime import AutonomyMode

log = structlog.get_logger(__name__)

#: ``recursion_limit`` 的余量。LangGraph 按「超步」计数：一个节点算一步，
#: 而 ``agent_runs.max_steps`` 限制的是模型调用次数（一次调用 = 一个决策步）。
#: 不预留节点余量，一个「判断 → 调用 → 收尾」的小图就会在 1 步预算下先撞
#: ``GraphRecursionError`` 而不是给出可读的预算错误。
RECURSION_SLACK = 8


async def invoke_graph(
    graph: Any,
    task: GraphTask | None = None,
    *,
    agent_name: str,
    input: Mapping[str, object],
    workspace_id: UUID | None = None,
    user_id: UUID | None = None,
    goal: str | None = None,
    max_steps: int | None = None,
    max_cost: Decimal | None = None,
    max_tokens: int | None = None,
    autonomy_mode: str = AutonomyMode.SEMI_AUTO,
    conversation_id: UUID | None = None,
    model_connection_id: UUID | None = None,
    thread_id: str | None = None,
    tags: Sequence[str] = (),
    metadata: Mapping[str, object] | None = None,
    service: object | None = None,
    tools: Any = None,
    finish: bool = True,
) -> dict[str, Any]:
    """跑一张图，返回最终的 state（dict）。异常原样抛出，但 run 一定收尾。

    ``finish=False`` 给「图之后还有需要账本上下文的收尾动作」的 handler 用
    （例如出题后的向量去重）：run 保持 RUNNING，由调用方完成后再
    :func:`finish_run`，异常时 :func:`close_run_safely`。
    """
    ws = task.workspace_id if task is not None else workspace_id
    actor = task.created_by if task is not None else user_id
    if ws is None:
        raise ValueError("invoke_graph 需要 workspace_id：传 task，或显式给 workspace_id")
    task_id = task.id if task is not None else None
    attempt = task.attempt if task is not None else 1
    task_type = task.task_type if task is not None else None
    # 子任务把父 run 写在 input.parent_run_id 里（planner 排的子任务、delegate 投的任务）：
    # 图路径同样要挂上，否则「子 run 挂在计划 run 下」的成本树断掉。
    parent_run_id = _parent_run_id_of(task)

    steps = max(1, max_steps if max_steps is not None else settings.agent_max_steps)
    cost = max_cost if max_cost is not None else Decimal(str(settings.agent_max_cost_usd))
    tokens = max_tokens if max_tokens is not None else settings.agent_max_tokens

    tenant_token = set_worker_tenant(workspace_id=ws, user_id=actor)
    try:
        async with WorkerSession() as session:
            spec = await resolve_model(
                session,
                workspace_id=ws,
                user_id=actor,
                connection_id=model_connection_id,
            )
        run_id = await open_run(
            RunSpec(
                workspace_id=ws,
                agent_name=agent_name,
                goal=goal or f"{agent_name}：后台任务",
                task_id=task_id,
                parent_run_id=parent_run_id,
                attempt=attempt,
                autonomy_mode=autonomy_mode,
                max_steps=steps,
                max_tokens=tokens,
                max_cost=cost,
                conversation_id=conversation_id,
                created_by=actor,
                model_connection_id=model_connection_id,
            )
        )
        ctx = GraphContext(
            workspace_id=ws,
            run_id=run_id,
            agent_name=agent_name,
            user_id=actor,
            task_id=task_id,
            conversation_id=conversation_id,
            model_spec=spec,
            tools=tools,
            service=service,
        )
        config = build_config(
            ctx,
            task_type=task_type,
            max_steps=steps,
            thread_id=thread_id,
            tags=tags,
            metadata=metadata,
        )
        configure_langsmith()
        ctx_token = set_context(ctx)
        try:
            out = await graph.ainvoke(dict(input), config=config, context=ctx)
        except BaseException as exc:
            await close_run_safely(run_id, exc)
            raise
        finally:
            reset_context(ctx_token)
        result = _as_dict(out)
        # 业务 handler 需要 run_id 把落库记录回指审计行；作为结果元数据返回，
        # 不改变图自己的 state 契约。
        result.setdefault("run_id", str(run_id))
        if result.get("__interrupt__") or not finish:
            # interrupt：图挂起等人审批，run 保持 RUNNING 等 resume 收尾。
            # finish=False：调用方还有带 run_id 的收尾动作（如向量化）要做。
            return result
        await finish_run(run_id, output=result)
        return result
    finally:
        reset_worker_tenant(tenant_token)


async def stream_graph(
    graph: Any,
    task: GraphTask | None = None,
    *,
    agent_name: str,
    input: Mapping[str, object],
    workspace_id: UUID | None = None,
    user_id: UUID | None = None,
    goal: str | None = None,
    max_steps: int | None = None,
    max_cost: Decimal | None = None,
    max_tokens: int | None = None,
    conversation_id: UUID | None = None,
    model_connection_id: UUID | None = None,
    thread_id: str | None = None,
    tags: Sequence[str] = (),
    metadata: Mapping[str, object] | None = None,
    tools: Any = None,
) -> AsyncIterator[RunEvent]:
    """跑一张图并把过程翻成 :class:`RunEvent`（规范 §11 / E3）。

    ``graph.astream(..., stream_mode=["custom", "updates", "messages"])`` 的三路事件：

    - ``custom``：节点用 ``runtime.stream_writer`` 写的事件（tool / tool_result / answer）
    - ``messages``：``agent`` 节点流出的文本增量 → ``delta``（**决策步骤不发**，
      因为结构化决策节点不产文本增量）
    - ``updates``：节点状态更新（用来结尾的 done 与错误收尾）

    与 :func:`invoke_graph` 同一套账：开始开 ``agent_runs``、挂 ``LedgerCallback``、
    结尾 ``finish_run``；异常时产出 ``error`` 事件并收尾，**不把异常抛给 SSE**。
    """
    ws = task.workspace_id if task is not None else workspace_id
    actor = task.created_by if task is not None else user_id
    if ws is None:
        raise ValueError("stream_graph 需要 workspace_id：传 task，或显式给 workspace_id")
    steps = max(1, max_steps if max_steps is not None else settings.agent_max_steps)
    cost = max_cost if max_cost is not None else Decimal(str(settings.agent_max_cost_usd))
    tokens = max_tokens if max_tokens is not None else settings.agent_max_tokens

    tenant_token = set_worker_tenant(workspace_id=ws, user_id=actor)
    try:
        async with WorkerSession() as session:
            spec = await resolve_model(
                session,
                workspace_id=ws,
                user_id=actor,
                connection_id=model_connection_id,
            )
        run_id = await open_run(
            RunSpec(
                workspace_id=ws,
                agent_name=agent_name,
                goal=goal or f"{agent_name}：对话",
                attempt=task.attempt if task is not None else 1,
                max_steps=steps,
                max_tokens=tokens,
                max_cost=cost,
                conversation_id=conversation_id,
                created_by=actor,
                model_connection_id=model_connection_id,
            )
        )
        ctx = GraphContext(
            workspace_id=ws,
            run_id=run_id,
            agent_name=agent_name,
            user_id=actor,
            conversation_id=conversation_id,
            model_spec=spec,
            tools=tools,
        )
        config = build_config(
            ctx, task_type=None, max_steps=steps, thread_id=thread_id, tags=tags, metadata=metadata
        )
        configure_langsmith()
        rid = str(run_id)
        final: dict[str, Any] = {"run_id": rid}
        ctx_token = set_context(ctx)
        interrupted = False
        try:
            async for mode, chunk in graph.astream(
                dict(input),
                config=config,
                context=ctx,
                stream_mode=["custom", "updates", "messages"],
            ):
                if mode == "updates" and isinstance(chunk, dict) and chunk.get("__interrupt__"):
                    # 图挂在 interrupt()（写工具审批闸门）：run 保持 RUNNING，等
                    # POST /runs/{id}/resume 收尾 —— 与 invoke_graph 同口径，
                    # 不发 done、不 finish_run（否则挂起的 run 会被错记成完成）。
                    interrupted = True
                    pending = interrupt_payload(chunk.get("__interrupt__"))
                    if pending is not None:
                        yield RunEvent.for_approval_request(pending, run_id=rid)
                    continue
                event = _to_event(mode, chunk, rid)
                if event is not None:
                    yield event
                if mode == "updates" and isinstance(chunk, dict):
                    answer = chunk.get("answer")
                    if isinstance(answer, dict):
                        final["answer"] = answer.get("answer")
                        final["citations"] = answer.get("citations") or []
        except BaseException as exc:  # noqa: BLE001 - 流里错误也是数据
            await close_run_safely(run_id, exc)
            code = str(getattr(exc, "code", None) or type(exc).__name__)
            yield RunEvent.for_error(code, str(exc)[:500], run_id=rid)
            return
        finally:
            reset_context(ctx_token)
        if interrupted:
            return
        await finish_run(run_id, output=final)
        yield RunEvent.for_done(run_id=rid, **{"has_answer": bool(final.get("answer"))})
    finally:
        reset_worker_tenant(tenant_token)


def _to_event(mode: str, chunk: Any, run_id: str) -> RunEvent | None:
    """把一路 astream 输出翻成 RunEvent（或 None = 这条不对外）。"""
    if mode == "custom":
        if not isinstance(chunk, dict):
            return None
        kind = chunk.get("type")
        if kind == "delta":
            text = str(chunk.get("text") or "")
            return RunEvent.for_delta(text, run_id=run_id) if text else None
        if kind == "tool":
            return RunEvent.for_tool(str(chunk.get("tool") or ""), run_id=run_id)
        if kind == "tool_result":
            return RunEvent.for_tool_result(
                str(chunk.get("tool") or ""),
                {"ok": bool(chunk.get("ok")), "citations": int(chunk.get("citations") or 0)},
                run_id=run_id,
            )
        if kind == "answer":
            citations = chunk.get("citations")
            payload: dict[str, object] | None = (
                {"citations": list(citations)} if isinstance(citations, list) else None
            )
            return RunEvent(
                type="answer",
                content=str(chunk.get("text") or ""),
                payload=payload,
                run_id=run_id,
            )
        if kind == "ui":
            block = chunk.get("block")
            if not isinstance(block, dict):
                return None
            return RunEvent.for_ui(block, run_id=run_id)
        return None
    if mode == "messages":
        # chunk = (message_chunk, metadata)
        try:
            message_chunk, meta = chunk
        except (TypeError, ValueError):
            return None
        if str((meta or {}).get("langgraph_node") or "") != "agent":
            return None
        text = getattr(message_chunk, "content", "")
        if isinstance(text, str) and text:
            return RunEvent.for_delta(text, run_id=run_id)
    return None


def interrupt_payload(raw: Any) -> dict[str, object] | None:
    """``__interrupt__`` 的原始值 → 可 JSON 化的 dict（没有就 None）。

    LangGraph 给的是 ``Interrupt(value=...)`` 的元组（``ainvoke`` 的返回值里可能被
    ``_as_dict`` 转成别的形状），这里两种都认。
    """
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    for item in items:
        value: Any = getattr(item, "value", None)
        if value is None and isinstance(item, Mapping):
            value = item.get("value", item)
        if isinstance(value, Mapping):
            return {str(key): val for key, val in value.items()}
    return None


def _parent_run_id_of(task: GraphTask | None) -> UUID | None:
    """从任务入参里取 ``parent_run_id``（没有就 None）。"""
    raw = getattr(task, "input", None)
    if not isinstance(raw, Mapping):
        return None
    value = raw.get("parent_run_id")
    if isinstance(value, UUID):
        return value
    if isinstance(value, str) and value:
        try:
            return UUID(value)
        except ValueError:
            return None
    return None

def build_config(
    ctx: GraphContext,
    *,
    task_type: str | None,
    max_steps: int,
    thread_id: str | None = None,
    tags: Sequence[str] = (),
    metadata: Mapping[str, object] | None = None,
) -> dict[str, Any]:
    """一次图调用的 LangChain config：trace + 账本 + 步数上限 + 线程。"""
    config: dict[str, Any] = {
        "run_name": ctx.agent_name,
        "tags": trace_tags(agent_name=ctx.agent_name, task_type=task_type, extra=tags),
        "metadata": trace_metadata(
            run_id=ctx.run_id,
            workspace_id=ctx.workspace_id,
            task_id=ctx.task_id,
            extra=metadata,
        ),
        "callbacks": [LedgerCallback()],
        "recursion_limit": max_steps + RECURSION_SLACK,
        "configurable": {"run_id": str(ctx.run_id), "workspace_id": str(ctx.workspace_id)},
    }
    if thread_id:
        # 只有带 checkpointer 的图（orchestrator）才需要 thread_id = conversation_id。
        config["configurable"]["thread_id"] = thread_id
    return config


def _as_dict(out: Any) -> dict[str, Any]:
    """图输出 → 可落 ``agent_runs.output`` 的 JSON 安全 dict。"""
    if isinstance(out, Mapping):
        return {str(key): _jsonable(value) for key, value in out.items()}
    return {"output": _jsonable(out)}


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, UUID):
        return str(value)
    return str(value)


__all__ = ["RECURSION_SLACK", "build_config", "interrupt_payload", "invoke_graph", "stream_graph"]

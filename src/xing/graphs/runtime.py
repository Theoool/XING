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

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from pydantic import BaseModel

from xing.core.config import settings
from xing.db.worker import WorkerSession, reset_worker_tenant, set_worker_tenant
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


def use_langgraph(task_type: str) -> bool:
    """迁移期双轨开关：这个 task_type 现在走 LangGraph 吗？

    handler 里用它分叉：``if use_langgraph("check_opinion"): ...``。默认
    ``legacy`` —— 没切流的任务行为逐字节不变。
    """
    return settings.agent_backend_for(task_type) == "langgraph"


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
) -> dict[str, Any]:
    """跑一张图，返回最终的 state（dict）。异常原样抛出，但 run 一定收尾。"""
    ws = task.workspace_id if task is not None else workspace_id
    actor = task.created_by if task is not None else user_id
    if ws is None:
        raise ValueError("invoke_graph 需要 workspace_id：传 task，或显式给 workspace_id")
    task_id = task.id if task is not None else None
    attempt = task.attempt if task is not None else 1
    task_type = task.task_type if task is not None else None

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
            model_spec=spec,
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
        await finish_run(run_id, output=result)
        return result
    finally:
        reset_worker_tenant(tenant_token)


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


__all__ = ["RECURSION_SLACK", "build_config", "invoke_graph", "use_langgraph"]

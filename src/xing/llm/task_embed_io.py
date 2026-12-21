"""向量化的预留与结算：与对话账本同口径，但明细不存向量本身。

从 ``llm/task_runtime.py`` 拆出来只为守住文件体量 ratchet；它不是独立入口，
只被任务兼容层的 ``embed_texts`` 调用。
"""

from __future__ import annotations

import asyncio
import contextlib
import math
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.llm.ledger import BudgetExceeded, RunNotRunning
from xing.models.runtime import AgentRun, AgentRunStatus, LlmCall, LlmCallStatus


class EmbedInvalid(NonRetryableError):
    """向量条数 / 维度不合约。不可重试，重试只会把同样的错误再写一遍。"""

    code = "EMBED_INVALID"


def check_vectors(vectors: list[list[float]], *, expected: int, dimensions: int) -> None:
    if len(vectors) != expected:
        raise EmbedInvalid(f"向量条数不符：请求 {expected} 条，返回 {len(vectors)} 条")
    for index, vector in enumerate(vectors):
        if len(vector) != dimensions:
            raise EmbedInvalid(
                f"第 {index} 条向量维度是 {len(vector)}，列定义是 {dimensions} 维"
                "（换模型必须走迁移并重算全量）"
            )
        if not all(math.isfinite(value) for value in vector):
            raise EmbedInvalid(f"第 {index} 条向量含非有限值")


async def reserve_cost(session: Any, run_id: UUID, amount: Decimal) -> None:
    reserved = await session.scalar(
        update(AgentRun)
        .where(
            AgentRun.id == run_id,
            AgentRun.status == AgentRunStatus.RUNNING,
            AgentRun.total_cost + AgentRun.reserved_cost + amount <= AgentRun.max_cost,
        )
        .values(reserved_cost=AgentRun.reserved_cost + amount)
        .returning(AgentRun.id)
        .execution_options(synchronize_session=False)
    )
    if reserved is not None:
        return
    status = await session.scalar(select(AgentRun.status).where(AgentRun.id == run_id))
    if status != AgentRunStatus.RUNNING:
        raise RunNotRunning(f"run 已终结（status={status}）")
    budget = (
        await session.execute(
            select(AgentRun.total_cost, AgentRun.reserved_cost, AgentRun.max_cost).where(
                AgentRun.id == run_id
            )
        )
    ).one()
    raise BudgetExceeded(
        f"金额预算不足：已花 {budget[0]} + 已预留 {budget[1]} + 需要 {amount} > 上限 {budget[2]}"
    )


async def _next_call_seq(session: Any, run_id: UUID) -> int:
    value = await session.scalar(
        select(func.coalesce(func.max(LlmCall.call_seq), 0) + 1).where(LlmCall.run_id == run_id)
    )
    return int(value or 1)


async def _call_row(
    session: Any,
    *,
    run_id: UUID,
    workspace_id: UUID,
    purpose: str,
    step_no: int,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cost: Decimal,
    latency_ms: int,
    status: str,
    connection_id: UUID | None,
    billing_mode: str,
    error: dict[str, Any] | None = None,
) -> LlmCall:
    attempt = await session.scalar(select(AgentRun.attempt).where(AgentRun.id == run_id))
    return LlmCall(
        workspace_id=workspace_id,
        run_id=run_id,
        purpose=purpose,
        attempt=int(attempt or 1),
        step_no=step_no,
        call_seq=await _next_call_seq(session, run_id),
        model_provider=provider,
        model_name=model,
        connection_id=connection_id,
        billing_mode=billing_mode,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost=cost,
        latency_ms=latency_ms,
        status=status,
        completed_at=datetime.now(UTC),
        error=error,
    )


async def settle_success(
    *,
    run_id: UUID,
    workspace_id: UUID,
    amount: Decimal,
    purpose: str,
    step_no: int,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    actual: Decimal,
    latency_ms: int,
    connection_id: UUID | None,
    billing_mode: str,
) -> None:
    async with WorkerSession() as session:
        await session.execute(
            update(AgentRun)
            .where(AgentRun.id == run_id)
            .values(reserved_cost=func.greatest(AgentRun.reserved_cost - amount, Decimal(0)))
            .execution_options(synchronize_session=False)
        )
        session.add(
            await _call_row(
                session,
                run_id=run_id,
                workspace_id=workspace_id,
                purpose=purpose,
                step_no=step_no,
                provider=provider,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost=actual,
                latency_ms=latency_ms,
                status=LlmCallStatus.SUCCEEDED,
                connection_id=connection_id,
                billing_mode=billing_mode,
            )
        )
        await session.commit()


async def settle_failure(
    *,
    run_id: UUID,
    workspace_id: UUID,
    amount: Decimal,
    purpose: str,
    step_no: int,
    provider: str,
    model: str,
    exc: BaseException,
    connection_id: UUID | None = None,
    billing_mode: str = "PLATFORM",
) -> None:
    async def write() -> None:
        async with WorkerSession() as session:
            await session.execute(
                update(AgentRun)
                .where(AgentRun.id == run_id)
                .values(reserved_cost=func.greatest(AgentRun.reserved_cost - amount, Decimal(0)))
                .execution_options(synchronize_session=False)
            )
            session.add(
                await _call_row(
                    session,
                    run_id=run_id,
                    workspace_id=workspace_id,
                    purpose=purpose,
                    step_no=step_no,
                    provider=provider,
                    model=model,
                    input_tokens=0,
                    output_tokens=0,
                    cost=Decimal(0),
                    latency_ms=0,
                    status=LlmCallStatus.FAILED,
                    connection_id=connection_id,
                    billing_mode=billing_mode,
                    error={"code": type(exc).__name__, "message": str(exc)[:2000]},
                )
            )
            await session.commit()

    with contextlib.suppress(BaseException):
        await asyncio.shield(write())


__all__ = ["EmbedInvalid", "check_vectors", "reserve_cost", "settle_failure", "settle_success"]

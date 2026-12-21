"""账本回调：LangChain callback → ``agent_runs`` / ``llm_calls``（规范 §8）。

三件事，缺一件账就不平：

1. **钱先占后花**：``on_chat_model_start`` 里用条件 UPDATE 预留上界，占不到就
   抛 :class:`BudgetExceeded`（``raise_error = True``，所以它真的会中止这次
   模型调用，而不是被 LangChain 当作回调异常吞掉）。
2. **明细一定有行**：成功、失败都写 ``llm_calls``；``cost`` 只在这里写一次，
   ``agent_runs.total_*`` 由触发器 ``app.rollup_llm_call_cost`` 累加。
3. **步数就是调用次数**：一次模型调用 = 一个决策步。``agent_runs.step_count``
   在同一个事务里 +1，撞上 ``max_steps`` 即 :class:`StepBudgetExceeded`
   —— 与图侧的 ``recursion_limit`` 双保险。

每次调用的账本字段（purpose / 价格 / 计费方 / output_mode / prompt 版本 / schema）
都从 LangChain 的 ``metadata`` 里取：模型句柄（``llm/factory.ChatModel.metadata``）
和 ``llm/structured`` 把它们写进 config，回调只读不猜。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, NoReturn
from uuid import UUID

import structlog
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import LLMResult
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.llm.capabilities import TEXT
from xing.llm.pricing import ModelPrice, UnknownModel, cost_with, price_of, reserve_with
from xing.models.runtime import (
    AgentRun,
    AgentRunStatus,
    AutonomyMode,
    LlmCall,
    LlmCallStatus,
    LlmPurpose,
)

log = structlog.get_logger(__name__)

#: 预留额里额外算给模板包装 / 工具定义（JSON Schema）的字符数。
#: 只影响「先占多少」，结算时按真实 token 退回去，所以宁大勿小。
PROMPT_OVERHEAD_CHARS = 4096

#: 单条消息落库时的截断长度。
SNAPSHOT_CHARS = 20_000


class RunError(NonRetryableError):
    code = "RUN_ERROR"


class RunNotRunning(RunError):
    """run 已终结或不存在。继续调用没有意义。"""

    code = "RUN_NOT_RUNNING"


class BudgetExceeded(RunError):
    """金额（或 token）预算不足。重试不会变出钱来，直接终态。"""

    code = "BUDGET_EXCEEDED"


class StepBudgetExceeded(BudgetExceeded):
    code = "STEP_BUDGET_EXCEEDED"


class InvalidOutput(RunError):
    """结构化输出重试后仍不合约。重试没有意义：同样的 prompt 给同样的垃圾。"""

    code = "INVALID_OUTPUT"


@dataclass(frozen=True, slots=True)
class RunSpec:
    """开一次执行要的全部信息。缺省值就是「一次普通后台任务」。"""

    workspace_id: UUID
    agent_name: str
    goal: str
    task_id: UUID | None = None
    parent_run_id: UUID | None = None
    attempt: int = 1
    autonomy_mode: str = AutonomyMode.SEMI_AUTO
    max_steps: int = 12
    max_tokens: int = 200_000
    max_cost: Decimal = Decimal("2.0")
    conversation_id: UUID | None = None
    created_by: UUID | None = None
    model_connection_id: UUID | None = None


async def open_run(spec: RunSpec) -> UUID:
    """开一次执行：之后 ``agent_runs`` 里就有一行 —— 审计的起点。"""
    async with WorkerSession() as session:
        run = AgentRun(
            workspace_id=spec.workspace_id,
            task_id=spec.task_id,
            created_by=spec.created_by,
            model_connection_id=spec.model_connection_id,
            parent_run_id=spec.parent_run_id,
            conversation_id=spec.conversation_id,
            agent_name=spec.agent_name,
            attempt=spec.attempt,
            goal=spec.goal[:2000],
            autonomy_mode=spec.autonomy_mode,
            max_steps=spec.max_steps,
            max_tokens=spec.max_tokens,
            max_cost=spec.max_cost,
        )
        session.add(run)
        await session.flush()
        run_id = run.id
        await session.commit()
    log.info(
        "graph.run_started",
        run_id=str(run_id),
        agent=spec.agent_name,
        attempt=spec.attempt,
        max_cost=str(spec.max_cost),
    )
    return run_id


async def record_plan(run_id: UUID, plan: dict[str, Any]) -> None:
    """把计划写进 ``agent_runs.plan``。

    审计要能回答「这次执行当初打算做什么」—— 事后拿最终产物反推计划是做不到的。
    """
    async with WorkerSession() as session:
        await session.execute(
            update(AgentRun)
            .where(AgentRun.id == run_id)
            .values(plan=plan)
            .execution_options(synchronize_session=False)
        )
        await session.commit()

async def finish_run(run_id: UUID, *, output: dict[str, Any] | None = None) -> bool:
    """正常收尾。返回 False 表示 run 已经不在 RUNNING（被取消或已收尾）。"""
    async with WorkerSession() as session:
        ok = await session.scalar(
            update(AgentRun)
            .where(AgentRun.id == run_id, AgentRun.status == AgentRunStatus.RUNNING)
            .values(
                status=AgentRunStatus.SUCCEEDED,
                completed_at=datetime.now(UTC),
                output=output,
                reserved_cost=Decimal(0),
            )
            .returning(AgentRun.id)
            .execution_options(synchronize_session=False)
        )
        await session.commit()
    if ok is not None:
        log.info("graph.run_succeeded", run_id=str(run_id))
    return ok is not None


async def fail_run(run_id: UUID, *, code: str, message: str) -> bool:
    """异常收尾。预留额度一并释放，避免失败之后余额被永久占住。"""
    async with WorkerSession() as session:
        ok = await session.scalar(
            update(AgentRun)
            .where(AgentRun.id == run_id, AgentRun.status == AgentRunStatus.RUNNING)
            .values(
                status=AgentRunStatus.FAILED,
                completed_at=datetime.now(UTC),
                error={"code": code, "message": message[:2000]},
                reserved_cost=Decimal(0),
            )
            .returning(AgentRun.id)
            .execution_options(synchronize_session=False)
        )
        await session.commit()
    if ok is not None:
        log.warning("graph.run_failed", run_id=str(run_id), code=code)
    return ok is not None


async def close_run_safely(run_id: UUID, exc: BaseException) -> None:
    """异常收尾的尽力而为版：取消场景下绝不二次抛异常。"""
    code = getattr(exc, "code", None) or type(exc).__name__
    with contextlib.suppress(BaseException):
        await asyncio.shield(fail_run(run_id, code=str(code), message=str(exc)))


@dataclass(slots=True)
class _Pending:
    """一次进行中的模型调用：预留了多少钱、记在哪一步。"""

    workspace_id: UUID
    agent_run_id: UUID
    amount: Decimal
    step_no: int
    purpose: str
    model: str
    provider: str
    price: ModelPrice | None
    billing_mode: str
    connection_id: UUID | None
    started_at: float
    request: dict[str, Any]
    labels: dict[str, str | None] = field(default_factory=dict)


class LedgerCallback(AsyncCallbackHandler):
    """把每次模型调用记进账本。一次图执行挂一个实例（并发调用靠 run_id 区分）。"""

    #: 预算耗尽必须中止模型调用。LangChain 默认吞掉回调异常，必须显式打开。
    raise_error = True

    def __init__(self) -> None:
        super().__init__()
        self._pending: dict[str, _Pending] = {}

    # ------------------------------------------------------------ 调用开始
    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[BaseMessage]],
        *,
        run_id: UUID,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        meta = dict(metadata or {})
        agent_run_id = _uuid_or_none(meta.get("run_id"))
        workspace_id = _uuid_or_none(meta.get("workspace_id"))
        if agent_run_id is None or workspace_id is None:
            return
        purpose = str(meta.get("xing_purpose") or LlmPurpose.GENERATE)
        model = str(meta.get("xing_model") or meta.get("ls_model_name") or "unknown")
        provider = str(meta.get("xing_provider") or meta.get("ls_provider") or "unknown")
        price = _price_from_metadata(meta, model)
        max_out = (
            _int_or_none(meta.get("xing_max_output_tokens"))
            or _int_or_none(meta.get("xing_price_max_output"))
            or settings.llm_max_output_tokens
        )
        # 兼容层（llm/task_runtime.py）由调用方显式 begin_step，并可能带模型端联网
        # 注入的正文。这两个值只能来自调用方，回调自己猜不出来；图路径不传，行为不变。
        overhead = _int_or_none(meta.get("xing_prompt_overhead")) or PROMPT_OVERHEAD_CHARS
        prompt_chars = sum(len(_text_of(item)) for batch in messages for item in batch) + overhead
        amount = (
            reserve_with(price, prompt_chars, max_out) if price is not None else Decimal(0)
        )
        step_no = await _reserve_and_step(
            agent_run_id=agent_run_id,
            amount=amount,
            step_no=_int_or_none(meta.get("xing_step_no")),
        )
        self._pending[str(run_id)] = _Pending(
            workspace_id=workspace_id,
            agent_run_id=agent_run_id,
            amount=amount,
            step_no=step_no,
            purpose=purpose,
            model=model,
            provider=provider,
            price=price,
            billing_mode=str(meta.get("xing_billing_mode") or "PLATFORM"),
            connection_id=_uuid_or_none(meta.get("xing_connection_id")),
            started_at=time.perf_counter(),
            request=_request_snapshot(messages, meta, prompt_chars),
            labels={
                # 没打标签就是裸文本调用（只有结构化路径才会写这个标签）。
                "output_mode": _str_or_none(meta.get("xing_output_mode")) or TEXT,
                "prompt_id": _str_or_none(meta.get("xing_prompt_id")),
                "prompt_version": _str_or_none(meta.get("xing_prompt_version")),
                "schema_id": _str_or_none(meta.get("xing_schema_id")),
                "schema_hash": _str_or_none(meta.get("xing_schema_hash")),
            },
        )

    # ------------------------------------------------------------ 调用结束
    async def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        pending = self._pending.pop(str(run_id), None)
        if pending is None:
            return
        input_tokens, output_tokens, text = _usage_of(response)
        latency_ms = int((time.perf_counter() - pending.started_at) * 1000)
        actual = (
            cost_with(pending.price, input_tokens, output_tokens)
            if pending.price is not None
            else Decimal(0)
        )
        over_budget = await _settle_success(
            pending=pending,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            actual=actual,
            latency_ms=latency_ms,
            response={"text": text[:SNAPSHOT_CHARS], "model": pending.model},
        )
        if over_budget:
            raise BudgetExceeded(over_budget)

    async def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        pending = self._pending.pop(str(run_id), None)
        if pending is None:
            return
        await _settle_failure(pending=pending, exc=error)


# ---------------------------------------------------------------- 内部实现


def _uuid_or_none(value: object) -> UUID | None:
    if isinstance(value, UUID):
        return value
    if isinstance(value, str) and value:
        try:
            return UUID(value)
        except ValueError:
            return None
    return None


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _int_or_none(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _decimal_or_none(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None


def _price_from_metadata(meta: dict[str, Any], model: str) -> ModelPrice | None:
    """价格优先取调用方（BYOK 连接）给的，其次查全局价格表，未知就返回 None。"""
    input_price = _decimal_or_none(meta.get("xing_price_input"))
    output_price = _decimal_or_none(meta.get("xing_price_output"))
    if input_price is not None and output_price is not None:
        return ModelPrice(
            input_per_1k=input_price,
            output_per_1k=output_price,
            max_output_tokens=_int_or_none(meta.get("xing_price_max_output")) or 8192,
        )
    try:
        return price_of(model)
    except UnknownModel:
        log.warning("llm.unknown_price", model=model)
        return None


def _text_of(message: BaseMessage | None) -> str:
    if message is None:
        return ""
    content = message.content
    if isinstance(content, str):
        return content
    return str(content)


def _request_snapshot(
    messages: list[list[BaseMessage]], meta: dict[str, Any], prompt_chars: int
) -> dict[str, Any]:
    """脱敏后的往返：只留角色与正文，不带任何凭据。"""
    flat = [item for batch in messages for item in batch]
    system_text = "\n".join(
        _text_of(item) for item in flat if getattr(item, "type", "message") == "system"
    )
    return {
        "meta": {
            "purpose": meta.get("xing_purpose"),
            "model": meta.get("xing_model"),
            "prompt_chars": prompt_chars,
            # system 指纹：没有它，「这次输出是哪版提示词产生的」无法追溯。
            "prompt_hash": hashlib.sha256(system_text.encode("utf-8")).hexdigest()[:16],
            "prompt_id": meta.get("xing_prompt_id"),
            "prompt_version": meta.get("xing_prompt_version"),
            "schema_id": meta.get("xing_schema_id"),
        },
        "messages": [
            {"role": getattr(item, "type", "message"), "content": _text_of(item)[:SNAPSHOT_CHARS]}
            for item in flat[:50]
        ],
    }


def _usage_of(response: LLMResult) -> tuple[int, int, str]:
    """从 LLMResult 里取 token 与文本。usage_metadata 优先，llm_output 兜底。"""
    text = ""
    input_tokens = 0
    output_tokens = 0
    for generation_list in response.generations or []:
        for generation in generation_list:
            message = getattr(generation, "message", None)
            if message is not None and not text:
                text = _text_of(message)
                calls = getattr(message, "tool_calls", None) or []
                if not text and calls:
                    # 结构化调用没有正文，只有 tool call 的 args —— 那才是这次
                    # 「模型回了什么」的唯一证据，不能因为 content 为空就丢掉。
                    text = json.dumps(
                        [{"name": item.get("name"), "args": item.get("args")} for item in calls],
                        ensure_ascii=False,
                    )
            usage = getattr(message, "usage_metadata", None)
            if isinstance(usage, dict) and usage:
                input_tokens = input_tokens or int(usage.get("input_tokens") or 0)
                output_tokens = output_tokens or int(usage.get("output_tokens") or 0)
    if not input_tokens and not output_tokens:
        usage = (response.llm_output or {}).get("token_usage") or {}
        if isinstance(usage, dict):
            input_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            output_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    return input_tokens, output_tokens, text


async def _reserve_and_step(
    *, agent_run_id: UUID, amount: Decimal, step_no: int | None = None
) -> int:
    """一步 + 一次预留，同一个事务。0 行影响就是预算拒绝，翻译成准确原因。

    ``step_no`` 非空表示步数已由调用方在 ``begin_step`` 里记过账（兼容层路径）：
    这里只占额度并沿用那个序号，避免一次调用被计两步。图路径不传，仍是回调
    自己原子递增。
    """
    async with WorkerSession() as session:
        if step_no is None:
            stepped = await session.scalar(
                update(AgentRun)
                .where(
                    AgentRun.id == agent_run_id,
                    AgentRun.status == AgentRunStatus.RUNNING,
                    AgentRun.step_count < AgentRun.max_steps,
                )
                .values(step_count=AgentRun.step_count + 1)
                .returning(AgentRun.step_count)
                .execution_options(synchronize_session=False)
            )
            if stepped is None:
                await session.rollback()
                await _explain_step_rejection(agent_run_id)
            step_no = int(stepped)
        if amount > 0:
            reserved = await session.scalar(
                update(AgentRun)
                .where(
                    AgentRun.id == agent_run_id,
                    AgentRun.status == AgentRunStatus.RUNNING,
                    AgentRun.total_cost + AgentRun.reserved_cost + amount <= AgentRun.max_cost,
                )
                .values(reserved_cost=AgentRun.reserved_cost + amount)
                .returning(AgentRun.id)
                .execution_options(synchronize_session=False)
            )
            if reserved is None:
                await session.rollback()
                await _raise_budget(agent_run_id, amount)
        await session.commit()
    return int(step_no)


async def _explain_step_rejection(agent_run_id: UUID) -> NoReturn:
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(AgentRun.status, AgentRun.step_count, AgentRun.max_steps).where(
                    AgentRun.id == agent_run_id
                )
            )
        ).first()
    if row is None:
        raise RunNotRunning(f"run 不存在: {agent_run_id}")
    status, step_count, max_steps = row
    if status != AgentRunStatus.RUNNING:
        raise RunNotRunning(f"run 已终结（status={status}）")
    raise StepBudgetExceeded(f"步数预算耗尽（{step_count}/{max_steps}）")


async def _raise_budget(agent_run_id: UUID, amount: Decimal) -> NoReturn:
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(
                    AgentRun.status,
                    AgentRun.total_cost,
                    AgentRun.reserved_cost,
                    AgentRun.max_cost,
                ).where(AgentRun.id == agent_run_id)
            )
        ).first()
    if row is None:
        raise RunNotRunning(f"run 不存在: {agent_run_id}")
    status, total, reserved, max_cost = row
    if status != AgentRunStatus.RUNNING:
        raise RunNotRunning(f"run 已终结（status={status}）")
    raise BudgetExceeded(
        f"金额预算不足：已花 {total} + 已预留 {reserved} + 需要 {amount} > 上限 {max_cost}"
    )


async def _settle_success(
    *,
    pending: _Pending,
    input_tokens: int,
    output_tokens: int,
    actual: Decimal,
    latency_ms: int,
    response: dict[str, Any],
) -> str | None:
    """先释放预留、再插明细（触发器在 INSERT 时累加 total_cost）。

    返回非空字符串表示 token 预算被顶破：这时明细行**写不进去**（触发器会把
    ``agent_runs.total_tokens`` 顶破 CHECK），所以只释放预留并让调用方以
    ``BudgetExceeded`` 终态，原因由 ``agent_runs.error`` 记。
    """
    tokens = input_tokens + output_tokens
    for attempt in range(3):
        async with WorkerSession() as session:
            await session.execute(
                update(AgentRun)
                .where(AgentRun.id == pending.agent_run_id)
                .values(
                    reserved_cost=func.greatest(AgentRun.reserved_cost - pending.amount, Decimal(0))
                )
                .execution_options(synchronize_session=False)
            )
            budget = (
                await session.execute(
                    select(AgentRun.total_tokens, AgentRun.max_tokens).where(
                        AgentRun.id == pending.agent_run_id
                    )
                )
            ).first()
            over: str | None = None
            if budget is not None and int(budget[0]) + tokens > int(budget[1]):
                over = f"token 预算超限（{budget[0]} + {tokens} > {budget[1]}）"
            else:
                row = await _llm_call_row(
                    session,
                    pending,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost=actual,
                    latency_ms=latency_ms,
                    status=LlmCallStatus.SUCCEEDED,
                    response=response,
                )
                session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                # call_seq 撞车（同一 run 并发调用）：回滚后重算序号再来。
                await session.rollback()
                if attempt == 2:
                    raise
                continue
            if over is not None:
                log.warning("llm.token_budget_exceeded", run_id=str(pending.agent_run_id))
            else:
                log.info(
                    "llm.call_succeeded",
                    run_id=str(pending.agent_run_id),
                    purpose=pending.purpose,
                    model=pending.model,
                    tokens=tokens,
                    cost=str(actual),
                    output_mode=pending.labels.get("output_mode"),
                )
            return over
    return None


async def _settle_failure(*, pending: _Pending, exc: BaseException) -> None:
    """失败也留明细：供应商可能已经计费，账本只记成功等于挑好看的记。"""

    async def _write() -> None:
        async with WorkerSession() as session:
            await session.execute(
                update(AgentRun)
                .where(AgentRun.id == pending.agent_run_id)
                .values(
                    reserved_cost=func.greatest(AgentRun.reserved_cost - pending.amount, Decimal(0))
                )
                .execution_options(synchronize_session=False)
            )
            session.add(
                await _llm_call_row(
                    session,
                    pending,
                    input_tokens=0,
                    output_tokens=0,
                    cost=Decimal(0),
                    latency_ms=int((time.perf_counter() - pending.started_at) * 1000),
                    status=LlmCallStatus.FAILED,
                    error={"code": type(exc).__name__, "message": str(exc)[:2000]},
                )
            )
            await session.commit()

    with contextlib.suppress(BaseException):
        await asyncio.shield(_write())


async def _next_call_seq(session: Any, run_id: UUID) -> int:
    value = await session.scalar(
        select(func.coalesce(func.max(LlmCall.call_seq), 0) + 1).where(LlmCall.run_id == run_id)
    )
    return int(value or 1)


async def _llm_call_row(
    session: Any,
    pending: _Pending,
    *,
    input_tokens: int,
    output_tokens: int,
    cost: Decimal,
    latency_ms: int,
    status: str,
    response: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
) -> LlmCall:
    """组一行 ``llm_calls``。``call_seq`` 与 ``attempt`` 在同一个事务里取。"""
    attempt = await session.scalar(
        select(AgentRun.attempt).where(AgentRun.id == pending.agent_run_id)
    )
    labels = pending.labels
    return LlmCall(
        workspace_id=pending.workspace_id,
        run_id=pending.agent_run_id,
        purpose=pending.purpose,
        attempt=int(attempt or 1),
        step_no=pending.step_no,
        call_seq=await _next_call_seq(session, pending.agent_run_id),
        model_provider=pending.provider,
        model_name=pending.model,
        connection_id=pending.connection_id,
        billing_mode=pending.billing_mode,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost=cost,
        latency_ms=latency_ms,
        status=status,
        completed_at=datetime.now(UTC),
        error=error,
        request=pending.request,
        response=response,
        output_mode=labels.get("output_mode"),
        prompt_id=labels.get("prompt_id"),
        prompt_version=labels.get("prompt_version"),
        schema_id=labels.get("schema_id"),
        schema_hash=labels.get("schema_hash"),
    )


__all__ = [
    "BudgetExceeded",
    "InvalidOutput",
    "LedgerCallback",
    "RunError",
    "RunNotRunning",
    "RunSpec",
    "StepBudgetExceeded",
    "close_run_safely",
    "fail_run",
    "finish_run",
    "open_run",
    "record_plan",
]

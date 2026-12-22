"""非图路径的模型调用（直接调用，与图共用同一本账）。

图路径（``graph.invoke``）由 ``graphs/runtime.invoke_graph`` 开 run、设 contextvar、
挂 ``LedgerCallback``，节点里用 ``runtime.context.model(...)`` 取模型句柄；
服务层 / 领域层那些「不在 StateGraph 里的一次调用」（ASK 问答、线索判定、摘要
兜底、brief 编译等）用这里的 API：

    run_id = await direct.start_run(direct.RunSpec(workspace_id=..., agent_name=..., ...))
    try:
        step_no = await direct.begin_step(run_id)
        draft = await direct.call_structured(run_id, purpose=..., step_no=step_no, ...)
        await direct.finish_run(run_id, output=...)
    except Exception as exc:
        await direct.close_run_safely(run_id, exc)
        raise

两边共用 ``llm/factory``（模型解析 + 唯一客户端实例化）、``llm/structured``
（结构化输出 + 降级）与 ``llm/ledger``（``agent_runs`` / ``llm_calls``）。
向量化走 ``llm/embedding.py``（这里为了老调用方再导出一次 ``embed_texts``）。
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any, cast
from uuid import UUID

import structlog
from langchain_core.messages import AIMessageChunk, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel
from sqlalchemy import select, update

from xing.core.actor import get_model_actor
from xing.core.config import settings
from xing.db.worker import WorkerSession
from xing.llm.embedding import EmbedInvalid, embed_texts
from xing.llm.factory import ChatModel, ModelSpec, chat_model, resolve_model
from xing.llm.ledger import (
    BudgetExceeded,
    InvalidOutput,
    LedgerCallback,
    RunError,
    RunNotRunning,
    RunSpec,
    StepBudgetExceeded,
    open_run,
)
from xing.llm.ledger import close_run_safely as _close_run_safely
from xing.llm.ledger import fail_run as _fail_run
from xing.llm.ledger import finish_run as _finish_run
from xing.llm.ledger import record_plan as _record_plan
from xing.llm.structured import structured
from xing.models.runtime import AgentRun, AgentRunStatus, LlmPurpose

log = structlog.get_logger(__name__)

DeltaCallback = Callable[[str], Awaitable[None]]

PROMPT_OVERHEAD_CHARS = 32


@dataclass(frozen=True, slots=True)
class TaskResponse:
    """直接调用的最小结果：调用方只读 ``text`` / ``model``。"""

    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    request: dict[str, Any] | None = None
    response: dict[str, Any] | None = None
    workspace_id: UUID | None = None


#: run_id → (workspace_id, ModelSpec)。避免每次调用都做一次模型连接解析。
#: 只缓存成功解析；run 收尾时清掉，防止长驻进程里无限增长。
_RUNS: dict[UUID, tuple[UUID, ModelSpec]] = {}


def chunk_text(text: str, *, size: int = 24) -> Iterator[str]:
    """把完整文本切成固定大小的增量（stub / 非真流式网关的逐段下发）。"""
    if not text:
        return
    for start in range(0, len(text), size):
        yield text[start : start + size]


def _text(message: BaseMessage | None) -> str:
    if message is None:
        return ""
    content = message.content
    return content if isinstance(content, str) else str(content)


async def start_run(spec: RunSpec) -> UUID:
    """开一次执行：解析模型 + 写 ``agent_runs``，返回 run_id。"""
    actor = get_model_actor()
    created_by = spec.created_by or (actor.user_id if actor else None)
    if created_by != spec.created_by:
        spec = replace(spec, created_by=created_by)
    async with WorkerSession() as session:
        model_spec = await resolve_model(
            session,
            workspace_id=spec.workspace_id,
            user_id=created_by,
            connection_id=spec.model_connection_id,
        )
    run_id = await open_run(spec)
    _RUNS[run_id] = (spec.workspace_id, model_spec)
    return run_id


async def begin_step(run_id: UUID) -> int:
    """原子递增一步。``0`` 行影响就是预算/状态拒绝，翻译成准确原因。"""
    async with WorkerSession() as session:
        value = await session.scalar(
            update(AgentRun)
            .where(
                AgentRun.id == run_id,
                AgentRun.status == AgentRunStatus.RUNNING,
                AgentRun.step_count < AgentRun.max_steps,
            )
            .values(step_count=AgentRun.step_count + 1)
            .returning(AgentRun.step_count)
            .execution_options(synchronize_session=False)
        )
        await session.flush()
    if value is None:
        await _explain_step_rejection(run_id)
    return int(value)  # type: ignore[arg-type]


async def _explain_step_rejection(run_id: UUID) -> None:
    async with WorkerSession() as session:
        row = (
            await session.execute(
                select(AgentRun.status, AgentRun.step_count, AgentRun.max_steps).where(
                    AgentRun.id == run_id
                )
            )
        ).first()
    if row is None:
        raise RunNotRunning(f"run 不存在: {run_id}")
    status, step_count, max_steps = row
    if status != AgentRunStatus.RUNNING:
        raise RunNotRunning(f"run 已终结（status={status}）")
    raise StepBudgetExceeded(f"步数预算耗尽（{step_count}/{max_steps}）")


async def _context_for(run_id: UUID) -> tuple[UUID, ModelSpec]:
    cached = _RUNS.get(run_id)
    if cached is not None:
        return cached
    async with WorkerSession() as session:
        run = await session.get(AgentRun, run_id)
        if run is None:
            raise RunNotRunning(f"run 不存在: {run_id}")
        spec = await resolve_model(
            session,
            workspace_id=run.workspace_id,
            user_id=run.created_by,
            connection_id=run.model_connection_id,
        )
    value = (run.workspace_id, spec)
    _RUNS[run_id] = value
    return value


def _chat_for(
    spec: ModelSpec,
    *,
    purpose: str,
    model: str | None,
    escalate: int,
    temperature: float | None,
    max_output_tokens: int | None,
) -> ChatModel:
    if model is not None:
        spec = replace(spec, fast_model=model, smart_model=model)
    return chat_model(
        spec,
        purpose=purpose,
        escalate=escalate,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
    )


def _downgrade(spec: ModelSpec, model: str) -> str | None:
    """预算不够时可以退到的更便宜模型：只有「当前是 smart 档且 fast 档确实不同」才成立。"""
    if model != spec.smart_model or spec.fast_model == spec.smart_model:
        return None
    return spec.fast_model


def _config(
    *,
    run_id: UUID,
    workspace_id: UUID,
    chat: ChatModel,
    step_no: int,
    system: str,
    prompt: str,
    max_output_tokens: int | None,
    prompt_overhead: int | None,
) -> RunnableConfig:
    meta: dict[str, object] = dict(chat.metadata())
    meta.update(
        {
            "run_id": str(run_id),
            "workspace_id": str(workspace_id),
            "xing_step_no": step_no,
            "xing_prompt_overhead": (
                PROMPT_OVERHEAD_CHARS if prompt_overhead is None else prompt_overhead
            ),
        }
    )
    if max_output_tokens is not None:
        meta["xing_max_output_tokens"] = max_output_tokens
    # 拆开传 system / prompt 是为了让「预留是花费上界」这条不变量算得准：
    # 拼成一坨再切开，system 那部分要么算重要么算漏。
    meta["xing_prompt_chars"] = len(system) + len(prompt)
    return cast(
        RunnableConfig,
        {"metadata": meta, "tags": [chat.purpose], "callbacks": [LedgerCallback()]},
    )


def _response(
    text: str, chat: ChatModel, message: BaseMessage | None, workspace_id: UUID
) -> TaskResponse:
    usage = getattr(message, "usage_metadata", None) or {}
    request = {
        "meta": {
            "purpose": chat.purpose,
            "model": chat.model,
            "prompt_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
        }
    }
    return TaskResponse(
        text=text,
        model=chat.model,
        input_tokens=int(usage.get("input_tokens") or 0),
        output_tokens=int(usage.get("output_tokens") or 0),
        request=request,
        response={"text": text[:20_000], "model": chat.model},
        workspace_id=workspace_id,
    )


async def call_model(
    run_id: UUID,
    *,
    purpose: str,
    step_no: int,
    prompt: str,
    system: str = "",
    model: str | None = None,
    max_output_tokens: int | None = None,
    web_search: bool = False,
    prompt_overhead: int | None = None,
    temperature: float | None = None,
    escalate: int = 0,
) -> TaskResponse:
    """选模型 → 调用一次；预算不够时降一档再试一次。"""
    overhead = (
        settings.search_context_chars if web_search and prompt_overhead is None else prompt_overhead
    )
    workspace_id, spec = await _context_for(run_id)
    chat = _chat_for(
        spec,
        purpose=purpose,
        model=model,
        escalate=escalate,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
    )

    async def ask(chat: ChatModel) -> TaskResponse:
        config = _config(
            run_id=run_id,
            workspace_id=workspace_id,
            chat=chat,
            step_no=step_no,
            system=system,
            prompt=prompt,
            max_output_tokens=max_output_tokens,
            prompt_overhead=overhead,
        )
        messages = (
            [SystemMessage(content=system), HumanMessage(content=prompt)]
            if system
            else [HumanMessage(content=prompt)]
        )
        message = await chat.llm.ainvoke(messages, config=config)
        return _response(_text(message), chat, message, workspace_id)

    try:
        return await ask(chat)
    except BudgetExceeded as exc:
        cheaper = (
            None
            if exc.code != "BUDGET_EXCEEDED" or model is not None
            else _downgrade(spec, chat.model)
        )
        if cheaper is None:
            raise
        log.warning(
            "llm.direct.budget_downgrade",
            run_id=str(run_id),
            purpose=purpose,
            from_model=chat.model,
            to_model=cheaper,
        )
        fallback = _chat_for(
            spec,
            purpose=purpose,
            model=cheaper,
            escalate=0,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )
        return await ask(fallback)


async def call_model_stream(
    run_id: UUID,
    *,
    purpose: str,
    step_no: int,
    prompt: str,
    on_delta: DeltaCallback | None = None,
    system: str = "",
    model: str | None = None,
    max_output_tokens: int | None = None,
    web_search: bool = False,
    prompt_overhead: int | None = None,
    temperature: float | None = None,
    escalate: int = 0,
) -> TaskResponse:
    """流式版：增量交给 ``on_delta``，返回值与结算路径与非流式同形。"""
    workspace_id, spec = await _context_for(run_id)
    overhead = (
        settings.search_context_chars if web_search and prompt_overhead is None else prompt_overhead
    )
    chat = _chat_for(
        spec,
        purpose=purpose,
        model=model,
        escalate=escalate,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
    )

    config = _config(
        run_id=run_id,
        workspace_id=workspace_id,
        chat=chat,
        step_no=step_no,
        system=system,
        prompt=prompt,
        max_output_tokens=max_output_tokens,
        prompt_overhead=overhead,
    )
    messages = (
        [SystemMessage(content=system), HumanMessage(content=prompt)]
        if system
        else [HumanMessage(content=prompt)]
    )
    full: AIMessageChunk | None = None
    buffered: str | None = None
    streaming = False
    try:
        async for raw in chat.llm.astream(messages, config=config):
            piece = cast(AIMessageChunk, raw)
            full = piece if full is None else full + piece
            if on_delta is None:
                continue
            text = _text(piece)
            if not streaming:
                if buffered is None:
                    # 先按住第一包：stub / 非流式网关只吐一整包，等确认没有后续
                    # 再按固定尺寸切片，首屏体验与旧实现一致。
                    buffered = text
                    continue
                streaming = True
                if buffered:
                    await on_delta(buffered)
                buffered = None
            if text:
                await on_delta(text)
    except BaseException:
        # 中途断开时，把已经拿到的第一包也交出去，再让异常继续上抛。
        if buffered and on_delta is not None:
            await on_delta(buffered)
        raise
    if full is None:
        raise RunError("模型没有返回任何内容")
    text = _text(full)
    if on_delta is not None and not streaming:
        for delta in chunk_text(text):
            await on_delta(delta)
    return _response(text, chat, full, workspace_id)


async def call_structured[ModelT: BaseModel](
    run_id: UUID,
    *,
    purpose: str,
    step_no: int,
    system: str,
    prompt: str,
    schema: type[ModelT],
    max_output_tokens: int | None = None,
    web_search: bool = False,
    prompt_overhead: int | None = None,
) -> ModelT:
    """要一个能通过 schema 校验的结构化输出；失败只给一次升档修复。"""
    overhead = (
        settings.search_context_chars
        if web_search and prompt_overhead is None
        else prompt_overhead
    )
    workspace_id, spec = await _context_for(run_id)
    chat = _chat_for(
        spec,
        purpose=purpose,
        model=None,
        escalate=0,
        temperature=0.2,
        max_output_tokens=max_output_tokens,
    )

    async def ask(chat: ChatModel, text: str, purpose_name: str) -> ModelT:
        config = _config(
            run_id=run_id,
            workspace_id=workspace_id,
            chat=chat,
            step_no=step_no,
            system=system,
            prompt=text,
            max_output_tokens=max_output_tokens,
            prompt_overhead=overhead if overhead is not None else PROMPT_OVERHEAD_CHARS,
        )
        messages = [SystemMessage(content=system), HumanMessage(content=text)]
        runner = structured(chat, schema)
        return cast(ModelT, await runner.ainvoke(messages, config=config))

    try:
        return await ask(chat, prompt, purpose)
    except InvalidOutput:
        repair = (
            f"{prompt}\n\n上一次输出无法解析为约定结构。"
            "请严格按约定结构重新输出，不要 Markdown 代码块，不要任何解释。"
        )
        smarter = _chat_for(
            spec,
            purpose=purpose,
            model=None,
            escalate=1,
            temperature=0.2,
            max_output_tokens=max_output_tokens,
        )
        return await ask(smarter, repair, LlmPurpose.REPAIR)


async def record_plan(run_id: UUID, plan: dict[str, Any]) -> None:
    await _record_plan(run_id, plan)


async def finish_run(run_id: UUID, *, output: dict[str, Any] | None = None) -> bool:
    _RUNS.pop(run_id, None)
    return await _finish_run(run_id, output=output)


async def fail_run(run_id: UUID, *, code: str, message: str) -> bool:
    _RUNS.pop(run_id, None)
    return await _fail_run(run_id, code=code, message=message)


async def close_run_safely(run_id: UUID, exc: BaseException) -> None:
    _RUNS.pop(run_id, None)
    await _close_run_safely(run_id, exc)


__all__ = [
    "BudgetExceeded",
    "DeltaCallback",
    "EmbedInvalid",
    "InvalidOutput",
    "PROMPT_OVERHEAD_CHARS",
    "RunError",
    "RunNotRunning",
    "RunSpec",
    "StepBudgetExceeded",
    "TaskResponse",
    "begin_step",
    "call_model",
    "call_model_stream",
    "call_structured",
    "chunk_text",
    "close_run_safely",
    "embed_texts",
    "fail_run",
    "finish_run",
    "record_plan",
    "start_run",
]

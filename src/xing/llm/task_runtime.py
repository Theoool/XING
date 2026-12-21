"""Task Runtime：旧 ``agents.runtime`` 的同形兼容层（G2 迁移期）。

旧 Runtime 自己实现 provider 调用、回放缓存与账本；这里保留它的**全部调用签名**，
内部换成 ``llm/factory``（模型解析 + 唯一实例化点）、``llm/ledger``（run 生命周期 +
``llm_calls``）与 ``llm/structured``（结构化输出 + 降级）。于是 14 个仍按旧 API 写的
模块只需要改一行 import，就能跟图栈共用同一套账本和模型网关。

与旧实现的差别（迁移期刻意接受）：

- **不再有回放缓存**。回放属于 provider 层，图栈从来不做；同一个 prompt 会真的
  再问一次模型。stub 下结果仍然确定，所以离线测试不受影响。
- **步数由调用方 ``begin_step`` 记**，回调只占额度并沿用传入的 ``step_no``；
  图路径不传，仍由 ``LedgerCallback`` 自己原子递增。
- ``shape`` 只用于让 stub 合成合法 JSON；真实模型靠 schema / prompt 约束。
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any, cast
from uuid import UUID

import structlog
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableConfig
from pydantic import BaseModel
from sqlalchemy import select, update

from xing.core.actor import get_model_actor
from xing.core.config import settings
from xing.db.worker import WorkerSession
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
from xing.llm.ledger import (
    close_run_safely as _close_run_safely,
)
from xing.llm.ledger import (
    fail_run as _fail_run,
)
from xing.llm.ledger import (
    finish_run as _finish_run,
)
from xing.llm.ledger import (
    record_plan as _record_plan,
)
from xing.llm.model_resolver import resolve_embedding
from xing.llm.pricing import cost_of, cost_with, reserve_upper_bound, reserve_with
from xing.llm.provider import EmbeddingProvider, LlmProvider, chunk_text, fill
from xing.llm.routing import downgrade
from xing.llm.structured import structured
from xing.llm.stub import StubChatModel
from xing.llm.task_embed_io import (
    EmbedInvalid,
    check_vectors,
    reserve_cost,
    settle_failure,
    settle_success,
)
from xing.models.runtime import AgentRun, AgentRunStatus, LlmPurpose

log = structlog.get_logger(__name__)

DeltaCallback = Callable[[str], Awaitable[None]]

PROMPT_OVERHEAD_CHARS = 32


@dataclass(frozen=True, slots=True)
class TaskResponse:
    """与旧 ``LlmResponse`` 同形的最小结果：调用方只读 ``text`` / ``model``。"""

    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    request: dict[str, Any] | None = None
    response: dict[str, Any] | None = None
    replayed: bool = False
    replay_key: str | None = None
    workspace_id: UUID | None = None


#: run_id → (workspace_id, ModelSpec)。避免每次调用都做一次模型连接解析。
#: 只缓存成功解析；run 收尾时清掉，防止长驻进程里无限增长。
_RUNS: dict[UUID, tuple[UUID, ModelSpec]] = {}


async def resolve_chat(session: Any, run: AgentRun) -> Any | None:
    """测试注入钩子：返回非 None 的旧 ``ResolvedChat`` 时绕过工厂，用它自己的 provider。

    生产路径恒为 None（一次 DB/密钥解析也不多做）。兼容它是因为一部分契约测试
    用假 provider 精确控制模型输出，而 stub 的合成值过不了业务机检。
    """
    return None


_DEFAULT_RESOLVE_CHAT = resolve_chat


def _text(message: BaseMessage | None) -> str:
    if message is None:
        return ""
    content = message.content
    return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)


class _LegacyProviderChat(BaseChatModel):
    """把旧 ``LlmProvider`` 包成 ``BaseChatModel``，只为兼容显式传 provider 的调用。"""

    provider: Any
    model_name: str
    shape: dict[str, Any] | None = None
    web_search: bool = False

    @property
    def _llm_type(self) -> str:
        return "xing-legacy-provider-compat"

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        system = "\n".join(_text(item) for item in messages if item.type == "system")
        prompt = "\n".join(_text(item) for item in messages if item.type == "human")
        response = await self.provider.complete(
            model=self.model_name,
            system=system,
            prompt=prompt,
            max_output_tokens=int(kwargs.get("max_tokens") or 2048),
            shape=self.shape,
            web_search=self.web_search,
        )
        message = AIMessage(
            content=response.text,
            usage_metadata={
                "input_tokens": response.input_tokens,
                "output_tokens": response.output_tokens,
                "total_tokens": response.input_tokens + response.output_tokens,
            },
        )
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError("旧 provider 只能异步调用；请用 _agenerate")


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
        await session.commit()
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


async def _injected_chat(
    run_id: UUID,
    *,
    purpose: str,
    model: str | None,
    escalate: int,
    shape: dict[str, Any] | None,
    web_search: bool,
) -> tuple[UUID, ChatModel] | None:
    """``resolve_chat`` 被测试替换过时，用注入的旧 provider 组一次模型调用。"""
    if resolve_chat is _DEFAULT_RESOLVE_CHAT:
        return None
    async with WorkerSession() as session:
        run = await session.get(AgentRun, run_id)
        if run is None:
            raise RunNotRunning(f"run 不存在: {run_id}")
        resolved = await resolve_chat(session, run)
    if resolved is None:
        return None
    chosen = model or resolved.model_for(purpose, escalate=escalate)
    provider = resolved.provider
    chat = ChatModel(
        llm=_LegacyProviderChat(
            provider=provider,
            model_name=chosen,
            shape=shape,
            web_search=web_search,
        ),
        purpose=purpose,
        provider=getattr(provider, "name", "legacy"),
        model=chosen,
        price=getattr(resolved, "price", None),
        billing_mode=getattr(resolved, "billing_mode", "PLATFORM"),
        connection_id=getattr(resolved, "connection_id", None),
    )
    return run.workspace_id, chat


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


def _with_shape(
    chat: ChatModel, shape: dict[str, Any] | None, json_object: bool
) -> Runnable[Any, Any]:
    """stub 按旧 shape 合成合法 JSON；真实网关只有 JSON 模式这一维需要显式打开。"""
    llm = chat.llm
    if shape and chat.provider == "stub":
        # 旧 shape 是 "str" / "repeat:8:str" 这套描述词，不是 JSON Schema。
        # 直接用 llm.bind(json_schema=shape) 会得到 null，所以沿用 fill()。
        stub = cast(StubChatModel, llm).model_copy(deep=True)
        stub.script = [json.dumps(fill(shape), ensure_ascii=False)]
        return stub
    if json_object and chat.provider == "openai":
        return llm.bind(response_format={"type": "json_object"})
    return llm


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
    provider: LlmProvider | None = None,
    model: str | None = None,
    max_output_tokens: int | None = None,
    allow_replay: bool = True,
    shape: dict[str, Any] | None = None,
    web_search: bool = False,
    prompt_overhead: int | None = None,
    temperature: float | None = None,
    json_object: bool = False,
    escalate: int = 0,
) -> TaskResponse:
    """选模型 → 调用一次；预算不够时降一档再试一次。

    ``allow_replay`` / ``provider`` 保留在签名里只为兼容旧调用方；前者在兼容层
    没有意义（不做回放），后者会包成 LangChain 模型走同一套账本。
    """
    del allow_replay
    overhead = (
        settings.search_context_chars if web_search and prompt_overhead is None else prompt_overhead
    )

    injected = await _injected_chat(
        run_id,
        purpose=purpose,
        model=model,
        escalate=escalate,
        shape=shape,
        web_search=web_search,
    )
    if injected is not None:
        workspace_id, chat = injected
        spec = None
    else:
        workspace_id, spec = await _context_for(run_id)
        if provider is not None:
            chosen = model or spec.model_for(purpose, escalate=escalate)
            chat = ChatModel(
                llm=_LegacyProviderChat(
                    provider=provider,
                    model_name=chosen,
                    shape=shape,
                    web_search=web_search,
                ),
                purpose=purpose,
                provider=getattr(provider, "name", "legacy"),
                model=chosen,
                price=None,
                billing_mode="PLATFORM",
            )
        else:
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
        llm = _with_shape(chat, shape, json_object)
        message = await llm.ainvoke(messages, config=config)
        return _response(_text(message), chat, message, workspace_id)

    if injected is not None or provider is not None:
        return await ask(chat)
    try:
        return await ask(chat)
    except BudgetExceeded as exc:
        cheaper = (
            None if exc.code != "BUDGET_EXCEEDED" or model is not None else downgrade(chat.model)
        )
        if cheaper is None or spec is None:
            raise
        log.warning(
            "task_runtime.budget_downgrade",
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
    provider: LlmProvider | None = None,
    model: str | None = None,
    max_output_tokens: int | None = None,
    allow_replay: bool = True,
    shape: dict[str, Any] | None = None,
    web_search: bool = False,
    prompt_overhead: int | None = None,
    temperature: float | None = None,
    escalate: int = 0,
) -> TaskResponse:
    """流式版：增量交给 ``on_delta``，返回值与结算路径与非流式同形。"""
    del allow_replay, shape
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
    if provider is not None:
        raise ValueError("call_model_stream 不支持显式 provider；请用 call_model")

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
    shape: dict[str, Any] | None = None,
    max_output_tokens: int | None = None,
    allow_replay: bool = True,
) -> ModelT:
    """要一个能通过 schema 校验的结构化输出；失败只给一次升档修复。"""
    del shape, allow_replay
    workspace_id, spec = await _context_for(run_id)

    async def ask(chat: ChatModel, text: str, purpose_name: str) -> ModelT:
        config = _config(
            run_id=run_id,
            workspace_id=workspace_id,
            chat=chat,
            step_no=step_no,
            system=system,
            prompt=text,
            max_output_tokens=max_output_tokens,
            prompt_overhead=PROMPT_OVERHEAD_CHARS,
        )
        messages = [SystemMessage(content=system), HumanMessage(content=text)]
        runner = structured(chat, schema)
        return cast(ModelT, await runner.ainvoke(messages, config=config))

    chat = _chat_for(
        spec,
        purpose=purpose,
        model=None,
        escalate=0,
        temperature=0.2,
        max_output_tokens=max_output_tokens,
    )
    try:
        return await ask(chat, prompt, purpose)
    except InvalidOutput:
        repair = (
            f"{prompt}\n\n上一次输出无法解析为约定结构。"
            "请只输出一个合法 JSON 对象，不要 Markdown 代码块，不要任何解释。"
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


async def embed_texts(
    run_id: UUID,
    *,
    texts: list[str],
    step_no: int = 0,
    provider: EmbeddingProvider | None = None,
) -> list[list[float]]:
    """一次批量向量化：预留 → 调用（事务外）→ 结算，与对话调用共用预算。"""
    if not texts:
        return []
    async with WorkerSession() as session:
        run = await session.get(AgentRun, run_id)
        if run is None:
            raise RunNotRunning(f"run 不存在: {run_id}")
        workspace_id = run.workspace_id
        resolved = (
            await resolve_embedding(session, workspace_id=workspace_id)
            if provider is None
            else None
        )

    if provider is None:
        assert resolved is not None
        prov = resolved.provider
        model = resolved.model
        dimensions = resolved.dimensions
        price = resolved.price
        connection_id = resolved.connection_id
        billing_mode = resolved.billing_mode
    else:
        prov = provider
        model = settings.embedding_model
        dimensions = settings.embedding_dim
        price = None
        connection_id = None
        billing_mode = "PLATFORM"

    prompt_chars = sum(len(text) for text in texts)
    amount = (
        reserve_with(price, prompt_chars, None)
        if price is not None
        else reserve_upper_bound(model, prompt_chars, None)
    )
    async with WorkerSession() as session:
        await reserve_cost(session, run_id, amount)
        await session.commit()

    started = time.perf_counter()
    try:
        response = await prov.embed(model=model, texts=texts, dimensions=dimensions)
    except BaseException as exc:
        await settle_failure(
            run_id=run_id,
            workspace_id=workspace_id,
            amount=amount,
            purpose=LlmPurpose.EMBED,
            step_no=step_no,
            provider=prov.name,
            model=model,
            exc=exc,
            connection_id=connection_id,
            billing_mode=billing_mode,
        )
        raise
    latency_ms = int((time.perf_counter() - started) * 1000)
    check_vectors(response.vectors, expected=len(texts), dimensions=dimensions)
    actual = (
        cost_with(price, response.input_tokens, 0)
        if price is not None
        else cost_of(model, response.input_tokens, 0)
    )
    await settle_success(
        run_id=run_id,
        workspace_id=workspace_id,
        amount=amount,
        purpose=LlmPurpose.EMBED,
        step_no=step_no,
        provider=prov.name,
        model=model,
        input_tokens=response.input_tokens,
        output_tokens=0,
        actual=actual,
        latency_ms=latency_ms,
        connection_id=connection_id,
        billing_mode=billing_mode,
    )
    return response.vectors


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
    "EmbedInvalid",
    "InvalidOutput",
    "RunError",
    "RunNotRunning",
    "RunSpec",
    "StepBudgetExceeded",
    "TaskResponse",
    "begin_step",
    "call_model",
    "call_model_stream",
    "call_structured",
    "close_run_safely",
    "embed_texts",
    "fail_run",
    "finish_run",
    "record_plan",
    "start_run",
]

"""向量化：embedding 客户端 + 预留/结算记账（与对话账本同口径，明细不存向量本身）。

入口是 :func:`embed_texts`：一个已开的 ``agent_runs`` 行 + 一段文本 → 向量列表，
同时写一条 ``llm_calls``（只记 token 与成本，不存向量）。

两类客户端：

- :class:`StubEmbedder` —— 确定性伪向量，测试与本地默认；
- :class:`OpenAIEmbedder` —— 走官方 SDK 的 ``/embeddings``。

BYOK 连接解析在 ``llm/model_resolver.py``（``resolve_embedding``）。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import math
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any, Protocol, cast
from uuid import UUID

from sqlalchemy import func, select, update

from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.llm.ledger import BudgetExceeded, RunNotRunning
from xing.llm.pricing import cost_of, cost_with, reserve_upper_bound, reserve_with
from xing.models.runtime import AgentRun, AgentRunStatus, LlmCall, LlmCallStatus, LlmPurpose


@dataclass(frozen=True, slots=True)
class EmbedResponse:
    """一次批量向量化的结果。

    ``vectors`` 按输入顺序一一对应 —— 顺序是**唯一**能把向量和文本对上的信息，
    供应商不会回传 id。数量对不上就是实现错了，必须由调用方校验（见
    :func:`embed_texts`），而不是先写库再发现。
    """

    vectors: list[list[float]]
    input_tokens: int
    model: str
    request: dict[str, Any] = field(default_factory=dict)
    response: dict[str, Any] = field(default_factory=dict)


class EmbeddingProvider(Protocol):
    """向量化能力。向量化不产文本、不走「用途 → 档位」的模型路由。"""

    name: str

    async def embed(self, *, model: str, texts: list[str], dimensions: int) -> EmbedResponse: ...


def _pseudo_vector(text: str, dimensions: int) -> list[float]:
    """由文本哈希决定的伪向量：确定性、单位长度、非零。

    - **确定性**：同一个文件重跑解析必须得到同一批向量，否则「重跑会不会改变
      检索结果」永远说不清，测试也没法复现。
    - **非零**：pgvector 的余弦距离对零向量无定义（返回 NaN），排序会静默错乱。
      这里先归一化，距离天然落在 [0, 2]。
    - **无语义**：测试不该依赖「这两个词意思接近」。
    """
    values: list[float] = []
    counter = 0
    while len(values) < dimensions:
        # sha512 = 64 字节 = 32 个 16 位切片，一次哈希填 32 维；
        # 用 sha256 只有一半。这里只是个桩，但十几次和二十几次哈希的差别
        # 会出现在每个用大文档跑集成测试的用例里。
        block = hashlib.sha512(f"{counter}\x00{text}".encode()).digest()
        for index in range(0, 64, 2):
            if len(values) >= dimensions:
                break
            # 每个 16 位切片映射到 [-1, 1)
            values.append(int.from_bytes(block[index : index + 2], "big") / 32767.5 - 1.0)
        counter += 1
    norm = math.sqrt(sum(value * value for value in values)) or 1.0
    return [value / norm for value in values]


class StubEmbedder:
    """确定性伪向量。token 数按字符数算 —— 字符数是 token 数的上界，所以预留额仍是上界。"""

    name = "stub"

    async def embed(self, *, model: str, texts: list[str], dimensions: int) -> EmbedResponse:
        return EmbedResponse(
            vectors=[_pseudo_vector(text, dimensions) for text in texts],
            input_tokens=sum(len(text) for text in texts),
            model=model,
            request={"count": len(texts), "dimensions": dimensions, "stub": True},
            response={"count": len(texts), "dimensions": dimensions, "stub": True},
        )


class OpenAIEmbedder:
    name = "openai"

    def __init__(self, *, api_key: str, base_url: str = "") -> None:
        # 延迟导入：不选 openai 的环境里不该因为缺包而起不来。
        import httpx
        from openai import AsyncOpenAI

        timeout = httpx.Timeout(
            settings.llm_request_timeout_seconds,
            connect=settings.llm_connect_timeout_seconds,
        )
        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url or None,
            # openai 3.x 的类型声明指向兼容 httpx 变体；运行时接受标准 httpx.Timeout。
            timeout=cast(Any, timeout),
            max_retries=settings.llm_max_retries,
        )

    async def embed(self, *, model: str, texts: list[str], dimensions: int) -> EmbedResponse:
        """批量向量化。直连 SDK 而不是 ``langchain_openai.OpenAIEmbeddings``。

        理由只有一条：**我们要 usage**。LangChain 的封装只回向量，把
        ``prompt_tokens`` 丢掉；而「预留是花费上界」这条不变量的结算依据正是
        usage。为了省十行代码而丢掉记账依据，等于让成本明细对不上账。

        ``dimensions`` 是 DashScope text-embedding-v3 的可选参数（1024/768/512）。
        我们显式传它，是为了让「写死在列类型里的 1024」与请求参数一致。
        兼容网关未必认这个字段，400 时退一步重发，长度仍由调用方校验。
        """
        payload: dict[str, Any] = {
            "model": model,
            "input": texts,
            "encoding_format": "float",
            "dimensions": dimensions,
        }
        try:
            resp = await self._client.embeddings.create(**payload)
        except Exception as exc:
            message = str(exc).lower()
            if "dimensions" not in message and "encoding_format" not in message:
                raise
            payload.pop("dimensions", None)
            payload.pop("encoding_format", None)
            resp = await self._client.embeddings.create(**payload)

        usage = resp.usage
        if usage is None:
            raise RuntimeError(
                "provider 未返回 usage，无法记账 —— 拒绝在无成本信息的调用上继续"
            )
        # 顺序是唯一能把向量与文本对上的信息。API 保证按 index 返回，
        # 但兼容实现不一定；显式排序比相信「它应该有序」便宜。
        ordered = sorted(resp.data, key=lambda item: item.index)
        return EmbedResponse(
            vectors=[list(item.embedding) for item in ordered],
            input_tokens=usage.prompt_tokens,
            model=model,
            request={"count": len(texts), "dimensions": dimensions, "model": model},
            response={
                "count": len(ordered),
                "dimensions": len(ordered[0].embedding) if ordered else 0,
            },
        )


@lru_cache(maxsize=1)
def get_embedder() -> EmbeddingProvider:
    """平台默认的向量化客户端（``settings.llm_provider``: stub / openai）。"""
    if (settings.llm_provider or "stub").strip().lower() == "openai":
        return OpenAIEmbedder(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
        )
    return StubEmbedder()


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
        await session.flush()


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
            await session.flush()

    with contextlib.suppress(BaseException):
        await asyncio.shield(write())


async def embed_texts(
    run_id: UUID,
    *,
    texts: list[str],
    step_no: int = 0,
) -> list[list[float]]:
    """一次批量向量化：预留 → 调用（事务外）→ 结算，与对话调用共用预算。"""
    if not texts:
        return []
    from xing.llm.model_resolver import resolve_embedding  # 延迟 import：避免环

    async with WorkerSession() as session:
        run = await session.get(AgentRun, run_id)
        if run is None:
            raise RunNotRunning(f"run 不存在: {run_id}")
        workspace_id = run.workspace_id
        resolved = await resolve_embedding(session, workspace_id=workspace_id)

    prov = resolved.provider
    model = resolved.model
    dimensions = resolved.dimensions
    price = resolved.price
    connection_id = resolved.connection_id
    billing_mode = resolved.billing_mode

    prompt_chars = sum(len(text) for text in texts)
    amount = (
        reserve_with(price, prompt_chars, None)
        if price is not None
        else reserve_upper_bound(model, prompt_chars, None)
    )
    async with WorkerSession() as session:
        await reserve_cost(session, run_id, amount)
        await session.flush()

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


__all__ = [
    "EmbedInvalid",
    "EmbedResponse",
    "EmbeddingProvider",
    "OpenAIEmbedder",
    "StubEmbedder",
    "_pseudo_vector",
    "check_vectors",
    "embed_texts",
    "get_embedder",
    "reserve_cost",
    "settle_failure",
    "settle_success",
]

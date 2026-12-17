"""LLM provider 抽象。

对外两个方法：

- ``complete``：给上下文、拿整段文本和 token 数（结构化输出 / worker 任务用）。
- ``stream``：同样的入参，但按文本增量迭代，结束后取聚合好的 :class:`LlmResponse`
  （聊天问答等「人正盯着等」的路径用）。工具调用、结构化输出仍放在上层用
  prompt + Pydantic 校验解决，直到真的需要函数调用再扩。

两个实现：

- :class:`StubProvider` 确定性、不联网。测试与本地开发默认用它。
  它对同一个输入永远给同一个输出，所以「录制回放」能被真实测试到。
- :class:`OpenAIProvider` 走官方 SDK。只在显式配置且有 key 时启用。

``request`` / ``response`` 是**脱敏后的完整往返**，直接落 ``llm_calls``：
它们既是回放的燃料，也是事后唯一能解释「模型当时看到了什么」的证据。
"""

import asyncio
import hashlib
import inspect
import json
import math
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Protocol, cast
from uuid import UUID

from xing.core.config import settings


@dataclass(frozen=True, slots=True)
class LlmResponse:
    text: str
    input_tokens: int
    output_tokens: int
    model: str
    #: 落库用。不含思维链，也不含任何凭据。
    request: dict[str, Any] = field(default_factory=dict)
    response: dict[str, Any] = field(default_factory=dict)
    #: 这次响应挂在哪个回放键上。由 Runtime 填，provider 不关心。
    #: 有了它，上层才能在「文本解析不过」时把这条输出从回放缓存里摘掉 ——
    #: 否则同一段坏文本会被重试原样复读，错误位置每次都一样。
    replay_key: str | None = None
    workspace_id: UUID | None = None
    #: 这条文本是从回放缓存复读的，不是这次真的问过模型。
    #: 结构化输出要据此区分「模型又错了」和「我们在放录音」。
    replayed: bool = False


class LlmStream(Protocol):
    """一次流式补全的句柄。

    先 ``async for delta in stream`` 消费文本增量；迭代结束后 ``await stream.result()``
    取聚合好的 :class:`LlmResponse`（与非流式 ``complete`` 同形，记账/回放共用）。
    中途取消或出错时调用 ``await stream.aclose()`` 释放供应商连接。
    """

    def __aiter__(self) -> AsyncIterator[str]: ...

    async def __anext__(self) -> str: ...

    async def result(self) -> LlmResponse: ...

    async def aclose(self) -> None: ...


class LlmProvider(Protocol):
    name: str

    async def complete(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        max_output_tokens: int,
        shape: dict[str, Any] | None = None,
        web_search: bool = False,
        temperature: float | None = None,
        json_object: bool = False,
    ) -> LlmResponse: ...

    async def stream(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        max_output_tokens: int,
        shape: dict[str, Any] | None = None,
        web_search: bool = False,
        temperature: float | None = None,
        json_object: bool = False,
    ) -> LlmStream: ...


def chunk_text(text: str, *, size: int = 24) -> Iterator[str]:
    """把完整文本切成固定大小的增量。

    只给「不是真流式」的路径用：stub、回放缓存、无引用时的固定话术。
    固定尺寸保证同一段文本每次切出来一样，测试可断言。
    """
    if not text:
        return
    for start in range(0, len(text), size):
        yield text[start : start + size]


@dataclass(frozen=True, slots=True)
class EmbedResponse:
    """一次批量向量化的结果。

    ``vectors`` 按输入顺序一一对应 —— 顺序是**唯一**能把向量和文本对上的信息，
    供应商不会回传 id。数量对不上就是实现错了，必须由调用方校验（见
    ``runtime.embed_texts``），而不是先写库再发现。
    """

    vectors: list[list[float]]
    input_tokens: int
    model: str
    request: dict[str, Any] = field(default_factory=dict)
    response: dict[str, Any] = field(default_factory=dict)


class EmbeddingProvider(Protocol):
    """向量化能力。

    与 :class:`LlmProvider` **分成两个 Protocol**，不合成一个：向量化不产文本、
    不参与回放，也不走「用途 → 档位 → 模型」的路由。合成一个只会让 stub 与
    每个未来的 provider 都被迫实现一个「不做也不影响」的方法。
    """

    name: str

    async def embed(self, *, model: str, texts: list[str], dimensions: int) -> EmbedResponse: ...


def fill(shape: Any) -> Any:
    """按 ``agents.schemas`` 的形状描述合成占位值。确定性，不依赖随机源。

    只被 ``StubProvider`` 与契约测试使用：它是「没有 key 时的模型」，
    不是业务逻辑的一部分。

    形状描述词的约定（``tests/test_agent_contracts.py`` 逐对校验）：

        "str" / "int" / "float" / "bool"   → 对应类型的最小占位值
        "enum:A|B"                         → 取第一个（Literal 的合法值）
        "repeat:N:<inner>"                 → N 个 ``inner``，用于「至少 N 条」的列表
        ["str"]                            → 3 个元素的列表（默认数量）
        {"k": "str"}                       → 对象

    ``repeat:`` 是为 ``title_options``（要求 8~12 条）加的：默认 3 个会直接
    过不了校验，于是 stub 链路要跑 repair，而 repair 用的还是同一个 stub、
    还是 3 个，最终 ``INVALID_OUTPUT`` —— 一个只有 stub 才会踩的假失败。
    """
    if isinstance(shape, str):
        if shape.startswith("enum:"):
            return shape[5:].split("|")[0]
        if shape.startswith("repeat:"):
            _, count, inner = shape.split(":", 2)
            return [fill(inner) for _ in range(int(count))]
        return {"str": "stub", "int": 1, "float": 0.5, "bool": True}[shape]
    if isinstance(shape, list):
        # 固定 3 个元素。带 ``min_length=3`` 的列表契约（选题候选）需要一个
        # 能通过校验的 stub 响应；只给 1 个会让契约测试假红。
        return [fill(shape[0]) for _ in range(3)] if shape else []
    return {key: fill(value) for key, value in shape.items()}


class LlmCallBudgetError(ValueError):
    """请求超过了统一配置的输入/输出预算。"""


class LlmCapacityError(TimeoutError):
    """所有模型槽位都被占用，请求未能在排队超时内获得并发额度。"""


def validate_call_budget(
    *,
    input_chars: int,
    max_output_tokens: int | None,
) -> None:
    """统一校验单次调用预算，任何 provider 都不能绕过。"""
    if input_chars > settings.llm_max_input_chars:
        raise LlmCallBudgetError(
            f"模型输入 {input_chars} 字符，超过上限 {settings.llm_max_input_chars}"
        )
    if max_output_tokens is not None:
        if max_output_tokens < 1:
            raise LlmCallBudgetError("max_output_tokens 必须大于 0")
        if max_output_tokens > settings.llm_max_output_tokens:
            raise LlmCallBudgetError(
                f"max_output_tokens={max_output_tokens} 超过统一上限 "
                f"{settings.llm_max_output_tokens}"
            )


class LlmCallLimiter:
    """进程内共享的模型并发闸门。

    Semaphore 绑定事件循环；测试会在不同 loop 间复用单例 provider，所以这里
    惰性创建并在 loop 变化时重建。生产环境只有一个 loop，行为等同普通 Semaphore。
    """

    def __init__(self) -> None:
        self._semaphore: asyncio.Semaphore | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _get(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._semaphore is None or self._loop is not loop:
            self._semaphore = asyncio.Semaphore(max(1, settings.llm_max_concurrency))
            self._loop = loop
        return self._semaphore

    async def acquire(self) -> None:
        semaphore = self._get()
        try:
            async with asyncio.timeout(max(0.001, settings.llm_queue_timeout_seconds)):
                await semaphore.acquire()
        except TimeoutError as exc:
            raise LlmCapacityError(
                "模型并发槽位已满，等待超过 "
                f"{settings.llm_queue_timeout_seconds:g}s"
            ) from exc

    def release(self) -> None:
        if self._semaphore is not None:
            self._semaphore.release()


class StubProvider:
    """确定性 provider。

    给了 ``shape`` 就返回一个能通过 Pydantic 校验的 JSON 对象 —— 这是让
    「结构化输出」这条链路在无 key 环境里可测的唯一办法：不 stub、不 mock
    模型调用，只让这个 provider 按契约合成一个合法响应。
    没给 ``shape`` 就返回按 prompt 哈希决定的伪文本（写作类 Agent 用）。
    """

    name = "stub"

    async def complete(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        max_output_tokens: int,
        shape: dict[str, Any] | None = None,
        web_search: bool = False,
        temperature: float | None = None,
        json_object: bool = False,
    ) -> LlmResponse:
        validate_call_budget(
            input_chars=len(system) + len(prompt),
            max_output_tokens=max_output_tokens,
        )
        if shape is not None:
            body = json.dumps(fill(shape), ensure_ascii=False)
        else:
            digest = hashlib.sha256(f"{system}\x00{prompt}".encode()).hexdigest()
            seed = int(digest[:8], 16)
            # 输出长度在 120~520 字之间，且完全由 prompt 决定。
            body = _pseudo_text(seed, 120 + seed % 400)

        return LlmResponse(
            text=body,
            input_tokens=len(system) + len(prompt),
            output_tokens=len(body),
            model=model,
            request={
                "system": system,
                "prompt": prompt,
                "max_output_tokens": max_output_tokens,
                "web_search": web_search,
            },
            response={"text": body, "finish_reason": "stop", "stub": True},
        )

    async def stream(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        max_output_tokens: int,
        shape: dict[str, Any] | None = None,
        web_search: bool = False,
        temperature: float | None = None,
        json_object: bool = False,
    ) -> LlmStream:
        response = await self.complete(
            model=model,
            system=system,
            prompt=prompt,
            max_output_tokens=max_output_tokens,
            shape=shape,
            web_search=web_search,
            temperature=temperature,
            json_object=json_object,
        )
        return _StubStream(response)

    async def embed(self, *, model: str, texts: list[str], dimensions: int) -> EmbedResponse:
        """确定性伪向量。token 数按字符数算 —— 与 chat 的 stub 同一口径：
        字符数是 token 数的上界，所以预留额仍然是上界。"""
        validate_call_budget(input_chars=sum(len(text) for text in texts), max_output_tokens=None)
        return EmbedResponse(
            vectors=[_pseudo_vector(text, dimensions) for text in texts],
            input_tokens=sum(len(text) for text in texts),
            model=model,
            request={"count": len(texts), "dimensions": dimensions, "stub": True},
            response={"count": len(texts), "dimensions": dimensions, "stub": True},
        )


class _StubStream:
    """StubProvider 的流式句柄：把确定性文本按固定块吐出来。"""

    def __init__(self, response: LlmResponse, *, size: int = 24) -> None:
        self._chunks = list(chunk_text(response.text, size=size))
        self._index = 0
        self._response = response

    def __aiter__(self) -> "_StubStream":
        return self

    async def __anext__(self) -> str:
        if self._index >= len(self._chunks):
            raise StopAsyncIteration
        piece = self._chunks[self._index]
        self._index += 1
        return piece

    async def result(self) -> LlmResponse:
        if self._index < len(self._chunks):
            raise RuntimeError("stream 尚未读完，不能取 result()")
        return self._response

    async def aclose(self) -> None:
        self._index = len(self._chunks)


def _pseudo_text(seed: int, length: int) -> str:
    """由 seed 决定的伪文本。不追求可读，只追求确定且长度可控。"""
    pool = (
        "取舍的关键在于把不确定的东西变成可观测的指标而不是更长的计划"
        "内容的价值来自判断力重复劳动应该交给系统决定权留给人"
    )
    start = seed % len(pool)
    rotated = pool[start:] + pool[:start]
    return (rotated * (length // len(rotated) + 1))[:length]


def _pseudo_vector(text: str, dimensions: int) -> list[float]:
    """由文本哈希决定的伪向量：确定性、单位长度、非零。

    三条都是必须的：

    - **确定性**：同一个文件重跑解析必须得到同一批向量，否则「重跑会不会改变
      检索结果」永远说不清，测试也没法复现。
    - **非零**：pgvector 的余弦距离对零向量无定义（返回 NaN），排序会静默错乱。
      这里先归一化，距离天然落在 [0, 2]。
    - **无语义**：测试不该依赖「这两个词意思接近」。真需要语义的断言（RRF 命中
      路径）自己造向量，比指望一个 stub 假装懂中文可靠。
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


class OpenAIProvider:
    name = "openai"

    def __init__(
        self, *, api_key: str, base_url: str = "", enable_thinking: bool | None = None
    ) -> None:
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
        self._limiter = LlmCallLimiter()
        # None 表示完全不发这个字段：它是 qwen 系私有参数，发给 OpenAI 会 400。
        self._extra_body = {} if enable_thinking is None else {"enable_thinking": enable_thinking}

    def _call_limiter(self) -> LlmCallLimiter:
        """兼容测试里 object.__new__ 构造的轻量假 provider。"""
        limiter = getattr(self, "_limiter", None)
        if limiter is None:
            limiter = LlmCallLimiter()
            self._limiter = limiter
        return limiter

    def _chat_payload(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        max_output_tokens: int,
        web_search: bool,
        temperature: float | None,
        json_object: bool,
    ) -> dict[str, Any]:
        # shape 只对 stub 有意义：真实模型靠 system 里的输出指令，
        # 把结构描述塞进 prompt 只会多花 token。
        extra = dict(self._extra_body)
        if web_search:
            # 阿里云百炼 / DashScope 的联网检索开关。别的服务商不认这个字段，
            # 所以只有检索 Agent 显式要求时才发 —— 默认一条都不发。
            extra["enable_search"] = True

        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": max_output_tokens,
            "temperature": 0.7 if temperature is None else temperature,
            "extra_body": extra or None,
        }
        if json_object:
            # 让「合法 JSON」由解码保证，而不是靠 prompt 求模型守规矩。
            # 这条路走通之后，漏引号/把数组写成键值对这类坏法在生成阶段就不存在了。
            return {**payload, "response_format": {"type": "json_object"}}
        return payload

    async def complete(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        max_output_tokens: int,
        shape: dict[str, Any] | None = None,
        web_search: bool = False,
        temperature: float | None = None,
        json_object: bool = False,
    ) -> LlmResponse:
        validate_call_budget(
            input_chars=len(system) + len(prompt),
            max_output_tokens=max_output_tokens,
        )
        payload = self._chat_payload(
            model=model,
            system=system,
            prompt=prompt,
            max_output_tokens=max_output_tokens,
            web_search=web_search,
            temperature=temperature,
            json_object=json_object,
        )

        limiter = self._call_limiter()
        await limiter.acquire()
        try:
            try:
                resp = await self._client.chat.completions.create(**payload)
            except Exception as exc:
                # 兼容网关未必认 response_format，有的直接 400。退了这一步还能靠
                # prompt 与 ``runtime._quote_bare_values`` 兜住；不退就是整条链挂掉。
                if not json_object or "response_format" not in str(exc).lower():
                    raise
                payload.pop("response_format", None)
                resp = await self._client.chat.completions.create(**payload)
            choice = resp.choices[0]
            text = choice.message.content or ""
            usage = resp.usage
            if usage is None:
                raise RuntimeError(
                    "provider 未返回 usage，无法记账 —— 拒绝在无成本信息的调用上继续"
                )

            return LlmResponse(
                text=text,
                input_tokens=usage.prompt_tokens,
                output_tokens=usage.completion_tokens,
                model=model,
                request={
                    "system": system,
                    "prompt": prompt,
                    "max_output_tokens": max_output_tokens,
                    "web_search": web_search,
                    "temperature": payload["temperature"],
                    "json_object": json_object,
                },
                response={"text": text, "finish_reason": choice.finish_reason},
            )
        finally:
            limiter.release()

    async def stream(
        self,
        *,
        model: str,
        system: str,
        prompt: str,
        max_output_tokens: int,
        shape: dict[str, Any] | None = None,
        web_search: bool = False,
        temperature: float | None = None,
        json_object: bool = False,
    ) -> LlmStream:
        """流式补全。

        先请求 ``stream_options={"include_usage": True}``：大多数 OpenAI 兼容网关
        在最后一个 chunk 里回 usage，结算因此与非流式同口径。网关不认这个字段
        时会 400 —— 退一步去掉它重试，usage 缺失时用字符数上界估算（与 stub 同口径，
        预算预留本来就是按字符上界算的，不会结算撞顶）。
        """
        validate_call_budget(
            input_chars=len(system) + len(prompt),
            max_output_tokens=max_output_tokens,
        )
        payload = self._chat_payload(
            model=model,
            system=system,
            prompt=prompt,
            max_output_tokens=max_output_tokens,
            web_search=web_search,
            temperature=temperature,
            json_object=json_object,
        )
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
        limiter = self._call_limiter()
        await limiter.acquire()
        released = False

        def release_once() -> None:
            nonlocal released
            if not released:
                released = True
                limiter.release()

        try:
            try:
                raw = await self._client.chat.completions.create(**payload)
            except Exception as exc:
                message = str(exc).lower()
                if "stream_options" in message:
                    payload.pop("stream_options", None)
                    raw = await self._client.chat.completions.create(**payload)
                elif json_object and "response_format" in message:
                    payload.pop("response_format", None)
                    raw = await self._client.chat.completions.create(**payload)
                else:
                    raise

            return _OpenAIStream(
                raw,
                model=model,
                request={
                    "system": system,
                    "prompt": prompt,
                    "max_output_tokens": max_output_tokens,
                    "web_search": web_search,
                    "temperature": payload["temperature"],
                    "json_object": json_object,
                    "stream": True,
                },
                fallback_input_tokens=len(system) + len(prompt),
                release=release_once,
            )
        except BaseException:
            release_once()
            raise

    async def embed(self, *, model: str, texts: list[str], dimensions: int) -> EmbedResponse:
        """批量向量化。直连 SDK 而不是 ``langchain_openai.OpenAIEmbeddings``。

        理由只有一条：**我们要 usage**。LangChain 的封装只回向量，把
        ``prompt_tokens`` 丢掉；而「预留是花费上界」这条不变量的结算依据正是
        usage。为了省十行代码而丢掉记账依据，等于让成本明细对不上账。

        ``dimensions`` 是 DashScope text-embedding-v3 的可选参数（1024/768/512）。
        我们显式传它，是为了让「写死在列类型里的 1024」与请求参数一致 ——
        不传时默认值恰好也是 1024，但那是供应商的默认，不是我们的契约。
        兼容网关未必认这个字段，400 时退一步重发，长度仍由调用方校验。
        """
        validate_call_budget(
            input_chars=sum(len(text) for text in texts),
            max_output_tokens=None,
        )
        payload: dict[str, Any] = {
            "model": model,
            "input": texts,
            "encoding_format": "float",
            "dimensions": dimensions,
        }
        limiter = self._call_limiter()
        await limiter.acquire()
        try:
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
        finally:
            limiter.release()


class _OpenAIStream:
    """把 SDK 的流式响应包成「迭代 delta → 结束后取聚合结果」。"""

    def __init__(
        self,
        raw: Any,
        *,
        model: str,
        request: dict[str, Any],
        fallback_input_tokens: int,
        release: Callable[[], None] | None = None,
    ) -> None:
        self._raw = raw
        self._model = model
        self._request = request
        self._fallback_input_tokens = fallback_input_tokens
        self._release_callback = release
        self._released = False
        self._parts: list[str] = []
        self._usage: Any = None
        self._finish_reason: str | None = None
        self._done = False
        self._response: LlmResponse | None = None

    def _release(self) -> None:
        if not self._released:
            self._released = True
            if self._release_callback is not None:
                self._release_callback()

    def __aiter__(self) -> "_OpenAIStream":
        return self

    async def __anext__(self) -> str:
        if self._done:
            raise StopAsyncIteration
        try:
            while True:
                chunk = await self._raw.__anext__()
                choices = getattr(chunk, "choices", None) or []
                if choices:
                    choice = choices[0]
                    delta = getattr(choice, "delta", None)
                    content = getattr(delta, "content", None) if delta is not None else None
                    if content:
                        self._parts.append(content)
                        return str(content)
                    finish = getattr(choice, "finish_reason", None)
                    if finish:
                        self._finish_reason = str(finish)
                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    self._usage = usage
        except StopAsyncIteration:
            self._done = True
            self._finalize()
            raise
        except BaseException:
            self._done = True
            self._release()
            raise

    def _finalize(self) -> None:
        text = "".join(self._parts)
        usage = self._usage
        if usage is not None:
            input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
            output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        else:
            # 网关没有回 usage：字符数上界估算，与 StubProvider 同一口径。
            input_tokens = self._fallback_input_tokens
            output_tokens = len(text)
        self._response = LlmResponse(
            text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model=self._model,
            request=self._request,
            response={
                "text": text,
                "finish_reason": self._finish_reason or "stop",
                "streamed": True,
                "usage_estimated": usage is None,
            },
        )
        self._release()

    async def result(self) -> LlmResponse:
        if not self._done or self._response is None:
            raise RuntimeError("stream 尚未读完，不能取 result()")
        return self._response

    async def aclose(self) -> None:
        self._done = True
        try:
            close = getattr(self._raw, "close", None) or getattr(self._raw, "aclose", None)
            if close is None:
                return
            try:
                outcome = close()
                if inspect.isawaitable(outcome):
                    await outcome
            except Exception:  # noqa: BLE001 - 关闭失败不该盖掉主流程的异常/取消
                pass
        finally:
            self._release()


@lru_cache(maxsize=1)
def get_provider() -> LlmProvider:
    """按配置选 provider。默认 stub —— 没有 key 也能把整条链路跑通。"""
    if settings.llm_provider == "openai":
        if not settings.openai_api_key:
            raise RuntimeError("llm_provider=openai 但没有 openai_api_key")
        return OpenAIProvider(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            enable_thinking=settings.llm_enable_thinking,
        )
    return StubProvider()


@lru_cache(maxsize=1)
def get_embedder() -> EmbeddingProvider:
    """向量化用的 provider。

    与 chat **共用同一个实例**（``get_provider`` 有缓存，这里不会再建一个客户端）：
    同一网关、同一 key、同一份超时设置。分成两个客户端只会多一套连接池与
    一套需要同步的配置，换不来任何隔离 —— 它们本来就是同一个服务。
    """
    provider = get_provider()
    if not hasattr(provider, "embed"):
        raise RuntimeError(f"provider {provider.name!r} 不支持向量化")
    return cast(EmbeddingProvider, provider)

"""流式输出契约：增量 → runtime 记账 / 失败留痕。

用确定性的 stub，所以能逐段断言「增量拼接 == 完整文本」，同时验证
llm_calls 里仍然是与非流式同口径的一行明细。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import WorkerSession
from xing.db.worker import dispose as dispose_worker
from xing.llm import task_runtime as runtime
from xing.llm.factory import ChatModel
from xing.llm.provider import OpenAIProvider, StubProvider, chunk_text
from xing.models.runtime import LlmCall, LlmCallStatus


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'stream-test') returning id"
                ),
                {"email": f"stream-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('stream-test', :uid) returning id"
                ),
                {"uid": user_id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into workspace_members (workspace_id, user_id, role) "
                "values (:ws, :uid, 'OWNER')"
            ),
            {"ws": ws_id, "uid": user_id},
        )

    yield ws_id, user_id

    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": ws_id})
    await admin.dispose()


async def _calls(run_id: UUID) -> list[LlmCall]:
    async with WorkerSession() as session:
        return list(
            (
                await session.execute(
                    select(LlmCall).where(LlmCall.run_id == run_id).order_by(LlmCall.call_seq)
                )
            )
            .scalars()
            .all()
        )


class _FailingMidStreamChat(BaseChatModel):
    """吐两段之后断开的聊天模型：验证失败留痕与已生成部分不丢。"""

    @property
    def _llm_type(self) -> str:
        return "failing-mid-stream"

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any):
        raise RuntimeError("供应商断了")

    async def _astream(
        self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        for piece in ("第一段", "第二段"):
            yield ChatGenerationChunk(message=AIMessageChunk(content=piece))
        raise RuntimeError("供应商断了")


async def test_stub_stream_matches_complete():
    provider = StubProvider()
    kwargs: dict[str, Any] = {
        "model": "stub-1",
        "system": "sys",
        "prompt": "写一段关于取舍的话",
        "max_output_tokens": 300,
    }
    whole = await provider.complete(**kwargs)
    handle = await provider.stream(**kwargs)
    pieces = [piece async for piece in handle]
    result = await handle.result()

    assert len(pieces) > 1
    assert pieces == list(chunk_text(whole.text))
    assert "".join(pieces) == whole.text == result.text
    assert result.input_tokens == whole.input_tokens
    assert result.output_tokens == whole.output_tokens


async def test_call_model_stream_emits_deltas_and_settles(workspace):
    ws, _ = workspace
    run_id = await runtime.start_run(
        runtime.RunSpec(workspace_id=ws, agent_name="t", goal="stream")
    )
    step = await runtime.begin_step(run_id)
    pieces: list[str] = []

    async def on_delta(piece: str) -> None:
        pieces.append(piece)

    response = await runtime.call_model_stream(
        run_id,
        purpose="generate",
        step_no=step,
        prompt="写一段关于取舍的话" * 8,
        on_delta=on_delta,
    )

    assert len(pieces) > 1, "stub 单包也要按固定尺寸切片，保证首屏体验"
    assert "".join(pieces) == response.text
    calls = await _calls(run_id)
    assert len(calls) == 1
    assert calls[0].status == LlmCallStatus.SUCCEEDED
    assert calls[0].output_tokens == response.output_tokens
    assert calls[0].cost > 0


async def test_call_model_stream_failure_keeps_partial_text(workspace, monkeypatch):
    ws, _ = workspace
    run_id = await runtime.start_run(runtime.RunSpec(workspace_id=ws, agent_name="t", goal="boom"))
    step = await runtime.begin_step(run_id)
    pieces: list[str] = []

    async def collect(piece: str) -> None:
        pieces.append(piece)

    bad = ChatModel(
        llm=_FailingMidStreamChat(),
        purpose="generate",
        provider="stub",
        model="stub-1",
        price=None,
        billing_mode="PLATFORM",
    )
    monkeypatch.setattr(runtime, "_chat_for", lambda *args, **kwargs: bad)

    with pytest.raises(RuntimeError):
        await runtime.call_model_stream(
            run_id,
            purpose="generate",
            step_no=step,
            prompt="失败了也要留痕",
            on_delta=collect,
        )

    assert "".join(pieces) == "第一段第二段"
    calls = await _calls(run_id)
    assert len(calls) == 1
    call = calls[0]
    assert call.status == LlmCallStatus.FAILED
    assert call.error is not None and call.error["code"] == "RuntimeError"


class _FakeOpenAIStream:
    def __init__(self, chunks: list[Any]) -> None:
        self._chunks = list(chunks)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._chunks:
            raise StopAsyncIteration
        return self._chunks.pop(0)

    async def close(self) -> None:
        self.closed = True


class _FakeCompletions:
    def __init__(self, raw: _FakeOpenAIStream, *, reject_stream_options: bool = False) -> None:
        self._raw = raw
        self.reject_stream_options = reject_stream_options
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> _FakeOpenAIStream:
        self.calls.append(kwargs)
        if self.reject_stream_options and "stream_options" in kwargs:
            raise RuntimeError("unsupported parameter: stream_options")
        return self._raw


def _fake_openai_provider(completions: _FakeCompletions) -> OpenAIProvider:
    provider = object.__new__(OpenAIProvider)
    provider._extra_body = {}
    provider._client = SimpleNamespace(
        chat=SimpleNamespace(completions=completions)
    )
    return provider


def _chunk(content: str | None = None, finish_reason: str | None = None, usage: Any = None):
    choices = []
    if content is not None or finish_reason is not None:
        choices.append(
            SimpleNamespace(
                delta=SimpleNamespace(content=content), finish_reason=finish_reason
            )
        )
    return SimpleNamespace(choices=choices, usage=usage)


async def test_openai_stream_aggregates_deltas_and_usage():
    usage = SimpleNamespace(prompt_tokens=11, completion_tokens=22)
    raw = _FakeOpenAIStream(
        [
            _chunk("你好"),
            _chunk("世界"),
            _chunk(finish_reason="stop"),
            _chunk(usage=usage),
        ]
    )
    completions = _FakeCompletions(raw)
    provider = _fake_openai_provider(completions)

    handle = await provider.stream(
        model="m", system="sys", prompt="prompt", max_output_tokens=128
    )
    pieces = [piece async for piece in handle]
    result = await handle.result()
    await handle.aclose()

    assert pieces == ["你好", "世界"]
    assert result.text == "你好世界"
    assert (result.input_tokens, result.output_tokens) == (11, 22)
    assert result.response["streamed"] is True
    assert result.response["usage_estimated"] is False
    assert completions.calls[0]["stream"] is True
    assert completions.calls[0]["stream_options"] == {"include_usage": True}
    assert raw.closed is True


async def test_openai_stream_retries_without_stream_options_and_estimates_usage():
    raw = _FakeOpenAIStream([_chunk("第一段"), _chunk("第二段")])
    completions = _FakeCompletions(raw, reject_stream_options=True)
    provider = _fake_openai_provider(completions)

    handle = await provider.stream(
        model="m", system="sys", prompt="prompt", max_output_tokens=128
    )
    pieces = [piece async for piece in handle]
    result = await handle.result()

    assert pieces == ["第一段", "第二段"]
    assert len(completions.calls) == 2
    assert "stream_options" not in completions.calls[1]
    assert result.text == "第一段第二段"
    # usage 缺失 → 字符数上界估算（与 stub 同口径）
    assert result.input_tokens == len("sys") + len("prompt")
    assert result.output_tokens == len("第一段第二段")
    assert result.response["usage_estimated"] is True

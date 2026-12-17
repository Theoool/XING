"""模型调用的统一超时、并发与单次预算上限。"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from uuid import uuid4

import httpx
import openai
import pytest

from xing.agents.provider import (
    LlmCallBudgetError,
    LlmCallLimiter,
    LlmCapacityError,
    OpenAIProvider,
    validate_call_budget,
)
from xing.core.config import settings
from xing.services import lead_service


def test_openai_client_gets_explicit_timeout_and_no_hidden_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(openai, "AsyncOpenAI", FakeAsyncOpenAI)
    monkeypatch.setattr(settings, "llm_request_timeout_seconds", 42.0)
    monkeypatch.setattr(settings, "llm_connect_timeout_seconds", 7.0)
    monkeypatch.setattr(settings, "llm_max_retries", 0)

    OpenAIProvider(api_key="sk-test", base_url="https://example.com/v1")

    timeout = captured["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert timeout.read == 42.0
    assert timeout.connect == 7.0
    assert captured["max_retries"] == 0


def test_call_budget_rejects_oversized_input_and_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_max_input_chars", 10)
    monkeypatch.setattr(settings, "llm_max_output_tokens", 100)

    with pytest.raises(LlmCallBudgetError, match="输入"):
        validate_call_budget(input_chars=11, max_output_tokens=10)
    with pytest.raises(LlmCallBudgetError, match="max_output_tokens"):
        validate_call_budget(input_chars=5, max_output_tokens=101)


async def test_concurrency_gate_has_a_bounded_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_max_concurrency", 1)
    monkeypatch.setattr(settings, "llm_queue_timeout_seconds", 0.05)
    limiter = LlmCallLimiter()
    await limiter.acquire()
    try:
        with pytest.raises(LlmCapacityError):
            await asyncio.wait_for(limiter.acquire(), timeout=1.0)
    finally:
        limiter.release()


class _EmptyResult:
    def scalars(self):
        return []


class _FakeSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    async def execute(self, *_args: object, **_kwargs: object) -> _EmptyResult:
        return _EmptyResult()

    def add_all(self, values: list[object]) -> None:
        self.added.extend(values)

    async def commit(self) -> None:
        return None


async def test_online_lead_judge_is_bounded_by_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def judge_one(*_args: object, **_kwargs: object) -> list[object]:
        receiver = _args[1]
        if receiver.id == slow_id:
            await asyncio.sleep(30)
        return []

    fast_id, slow_id = uuid4(), uuid4()
    events = [
        SimpleNamespace(id=fast_id),
        SimpleNamespace(id=slow_id),
    ]
    monkeypatch.setattr(settings, "lead_judge_timeout_seconds", 0.05)
    monkeypatch.setattr(settings, "llm_max_concurrency", 2)
    monkeypatch.setattr(lead_service, "_judge_one", judge_one)

    async def fake_start_run(_spec: object) -> object:
        return uuid4()

    async def fake_finish_run(*_args: object, **_kwargs: object) -> bool:
        return True

    async def fake_close_run(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(lead_service.runtime, "start_run", fake_start_run)
    monkeypatch.setattr(lead_service.runtime, "finish_run", fake_finish_run)
    monkeypatch.setattr(lead_service.runtime, "close_run_safely", fake_close_run)

    started = time.monotonic()
    await lead_service.judge_events(
        _FakeSession(),
        workspace_id=uuid4(),
        brief=SimpleNamespace(version="v1"),
        events=events,
        limit=2,
    )
    assert time.monotonic() - started < 1.0

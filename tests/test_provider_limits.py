"""模型调用的统一超时、并发与单次预算上限。"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from xing.core.config import settings
from xing.services import lead_service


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
    async def slow_invoke(*_args: object, **_kwargs: object) -> dict[str, object]:
        await asyncio.sleep(30)
        return {}

    events = [
        SimpleNamespace(id=uuid4(), title="t1", summary="", full_text=""),
        SimpleNamespace(id=uuid4(), title="t2", summary="", full_text=""),
    ]
    brief = SimpleNamespace(version="v1", identity="x", pillars=[], guards=[], title_rules={})
    monkeypatch.setattr(settings, "lead_judge_timeout_seconds", 0.05)
    monkeypatch.setattr(lead_service, "invoke_graph", slow_invoke)

    started = time.monotonic()
    judged = await lead_service.judge_events(
        _FakeSession(),
        workspace_id=uuid4(),
        brief=brief,
        events=events,
        limit=2,
    )
    assert time.monotonic() - started < 1.0
    assert judged == {}

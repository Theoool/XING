"""Redis 实时失效通知与 SSE 订阅信号。"""

from __future__ import annotations

import asyncio
import json
from collections import deque
from types import SimpleNamespace
from uuid import uuid4

import pytest

from xing.api.v1.production import workflows as workflows_api
from xing.core import realtime
from xing.core.config import settings


class _FakePublishRedis:
    def __init__(self) -> None:
        self.published: list[tuple[str, str]] = []

    async def publish(self, channel: str, payload: str) -> int:
        self.published.append((channel, payload))
        return 1


async def test_notify_publishes_resource_refs(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = _FakePublishRedis()
    monkeypatch.setattr(realtime, "get_redis", lambda: redis)
    workspace_id = uuid4()
    await realtime.notify(
        workspace_id,
        workflow_refs=["work-abc", "work-abc", ""],
        work_ids=[],
    )
    assert len(redis.published) == 1
    channel, raw = redis.published[0]
    assert channel == realtime.workspace_channel(workspace_id)
    assert json.loads(raw) == {"workflow_refs": ["work-abc"], "work_ids": []}


async def test_notify_task_changed_maps_seed_and_run_refs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = _FakePublishRedis()
    monkeypatch.setattr(realtime, "get_redis", lambda: redis)
    workspace_id = uuid4()
    seed_id = uuid4()
    run_id = uuid4()
    task = SimpleNamespace(
        id=uuid4(),
        workspace_id=workspace_id,
        task_type="check_opinion",
        input={
            "seed_task_id": str(seed_id),
            "editorial_run_id": str(run_id),
            "topic_id": str(uuid4()),
        },
    )
    await realtime.notify_task_changed(task)
    payload = json.loads(redis.published[0][1])
    assert f"seed_{seed_id}" in payload["workflow_refs"]
    assert f"work_{run_id}" in payload["workflow_refs"]
    assert str(run_id) in payload["work_ids"]


class _FakePubSub:
    def __init__(self, messages: list[dict]) -> None:
        self.messages = deque(messages)
        self.channel: str | None = None
        self.closed = False

    async def subscribe(self, channel: str) -> None:
        self.channel = channel

    async def get_message(
        self, *, ignore_subscribe_messages: bool = False, timeout: float | None = None
    ):
        if self.messages:
            return self.messages.popleft()
        await asyncio.sleep(min(max(timeout or 0.001, 0.001), 0.005))
        return None

    async def aclose(self) -> None:
        self.closed = True


class _FakeSubscriberRedis:
    def __init__(self, messages: list[dict]) -> None:
        self.messages = messages

    def pubsub(self, *, ignore_subscribe_messages: bool) -> _FakePubSub:
        return _FakePubSub(self.messages)


async def test_watch_only_emits_changed_for_matching_resource(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unrelated = {"type": "message", "data": json.dumps({"workflow_refs": ["work_other"]})}
    matching = {
        "type": "message",
        "data": json.dumps({"workflow_refs": ["seed_target"], "work_ids": []}),
    }
    fake = _FakeSubscriberRedis([unrelated, matching])
    monkeypatch.setattr(realtime, "get_redis_subscriber", lambda: fake)
    monkeypatch.setattr(settings, "realtime_heartbeat_seconds", 0.02)
    monkeypatch.setattr(settings, "realtime_resync_seconds", 0.04)

    signals: list[str] = []
    generator = realtime.watch(uuid4(), workflow_ref="seed_target", max_seconds=0.15)
    async for signal in generator:
        signals.append(signal)
        if "changed" in signals:
            await generator.aclose()
            break
    assert signals[0] == "resync"
    assert signals[-1] == "changed"
    assert signals.count("changed") == 1


class _SessionContext:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *_args: object) -> None:
        return None


async def test_workflow_sse_queries_db_only_on_resync_and_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = SimpleNamespace(
        status="RUNNING",
        model_dump=lambda **_kwargs: {"status": "RUNNING"},
    )
    snapshot_calls = 0

    async def fake_snapshot(*_args: object, **_kwargs: object):
        nonlocal snapshot_calls
        snapshot_calls += 1
        return snapshot

    async def fake_bind(*_args: object, **_kwargs: object) -> None:
        return None

    async def fake_watch(*_args: object, **_kwargs: object):
        for signal in ("resync", "heartbeat", "heartbeat", "resync", "changed", "heartbeat"):
            yield signal

    monkeypatch.setattr(workflows_api, "SessionLocal", lambda: _SessionContext())
    monkeypatch.setattr(workflows_api, "bind_rls", fake_bind)
    monkeypatch.setattr(workflows_api.workflow_service, "get_snapshot", fake_snapshot)
    monkeypatch.setattr(workflows_api.workflow_service, "snapshot_signature", lambda _s: "sig")
    monkeypatch.setattr(workflows_api.realtime, "watch", fake_watch)

    response = await workflows_api.stream_workflow(
        uuid4(),
        "seed_target",
        SimpleNamespace(user_id=uuid4(), role="OWNER"),
    )
    chunks = [chunk async for chunk in response.body_iterator]
    assert sum("event: heartbeat" in chunk for chunk in chunks) == 3
    # 一次连接探活 + 两次 resync + 一次 changed；heartbeat 不访问数据库。
    assert snapshot_calls == 4

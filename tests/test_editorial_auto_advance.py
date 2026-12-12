"""任务成功后的自动推进：只推进 RUNNING 的 run，失败不影响任务。"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from xing.models.editorial import EditorialRunStatus
from xing.services import editorial_service
from xing.worker import runner


class _FakeSession:
    def __init__(self, run):
        self.run = run

    async def get(self, model, pk):
        return self.run


class _FakeCM:
    def __init__(self, run):
        self.run = run

    async def __aenter__(self):
        return _FakeSession(self.run)

    async def __aexit__(self, *exc_info):
        return False


def _run(status: str):
    return SimpleNamespace(
        id=uuid4(),
        workspace_id=uuid4(),
        created_by=uuid4(),
        status=status,
    )


def _task(workspace_id=None):
    return SimpleNamespace(
        id=uuid4(),
        workspace_id=workspace_id or uuid4(),
        task_type="write_content",
        input={"editorial_run_id": str(uuid4())},
    )


async def test_auto_advance_moves_running_run(monkeypatch):
    run = _run(EditorialRunStatus.RUNNING)
    monkeypatch.setattr(editorial_service, "WorkerSession", lambda: _FakeCM(run))
    calls: list[dict] = []

    async def fake_advance(session, **kwargs):
        calls.append(kwargs)
        return run, None, None

    monkeypatch.setattr(editorial_service, "advance", fake_advance)
    assert await editorial_service.auto_advance(run.id) is True
    assert calls and calls[0]["run_id"] == run.id
    assert calls[0]["workspace_id"] == run.workspace_id


async def test_auto_advance_ignores_finished_run(monkeypatch):
    run = _run(EditorialRunStatus.PASSED)
    monkeypatch.setattr(editorial_service, "WorkerSession", lambda: _FakeCM(run))
    calls: list[dict] = []

    async def fake_advance(session, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(editorial_service, "advance", fake_advance)
    assert await editorial_service.auto_advance(run.id) is False
    assert calls == []


async def test_runner_skips_when_flag_off(monkeypatch):
    monkeypatch.setattr(runner.settings, "editorial_auto_advance", False)
    called: list = []

    async def fake_auto(run_id):
        called.append(run_id)
        return True

    monkeypatch.setattr(editorial_service, "auto_advance", fake_auto)
    await runner._maybe_auto_advance(_task())
    assert called == []


async def test_runner_advances_task_with_run_ref(monkeypatch):
    monkeypatch.setattr(runner.settings, "editorial_auto_advance", True)
    called: list = []

    async def fake_auto(run_id):
        called.append(run_id)
        return True

    monkeypatch.setattr(editorial_service, "auto_advance", fake_auto)
    task = _task()
    await runner._maybe_auto_advance(task)
    assert called and str(called[0]) == task.input["editorial_run_id"]


async def test_runner_swallows_auto_advance_failure(monkeypatch):
    monkeypatch.setattr(runner.settings, "editorial_auto_advance", True)
    task = _task()
    events: list[dict] = []

    async def boom(run_id):
        raise RuntimeError("db down")

    async def fake_record(session, **kwargs):
        events.append(kwargs)

    monkeypatch.setattr(editorial_service, "auto_advance", boom)
    monkeypatch.setattr(runner, "WorkerSession", lambda: _FakeCM(None))
    monkeypatch.setattr(runner.activity_service, "record", fake_record)

    # 不抛异常 —— 自动推进是旁路。
    await runner._maybe_auto_advance(task)
    assert [item["event_type"] for item in events] == ["editorial.auto_advance_failed"]
    assert "db down" in events[0]["payload"]["error"]

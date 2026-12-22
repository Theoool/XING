"""``task.wait``：等任务结束，而不是反复轮询。

这个工具不是「方便」，是**算术前提**：一次深入任务要一两分钟，而一次 ReAct
只给 6 步、每步 2 次读调用。靠模型每步查一次 ``task.list``，12 次调用会全花在
「还没好」上 —— 于是「一句话跑完整条链」在步数上根本不成立。

所以这里测四件事，对应四种会让它失效的方式：

- 终态要能读到产出（否则它等于一个更慢的 ``task.list``）；
- 运行中要真的等，状态一变就返回（否则等待是假的）；
- 超时要如实说「还没完」，不能假装成功（否则模型会拿着空产出往下写）；
- 跨工作区读不到（``WorkerSession`` 绕过 RLS，租户过滤只能靠代码）。
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.graphs.tools import AgentToolContext, execute_tool
from xing.models.runtime import AgentRun
from xing.models.task import Task, TaskStatus

API = "/api/v1"


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


async def _make_workspace(client: AsyncClient) -> str:
    response = await client.post(f"{API}/workspaces", json={"name": f"wait-{uuid4()}"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture
async def workspaces(client: AsyncClient):
    first = await _make_workspace(client)
    second = await _make_workspace(client)
    yield first, second

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        # 显式按依赖顺序删：tool_calls.run_id 是 RESTRICT，级联删 agent_runs
        # 会被它挡住。顺序错了会看到一条跟本用例无关的外键报错。
        for workspace_id in (first, second):
            for table in ("tool_calls", "agent_runs", "tasks"):
                await conn.execute(
                    text(f"delete from {table} where workspace_id = :id"), {"id": workspace_id}
                )
            await conn.execute(text("delete from workspaces where id = :id"), {"id": workspace_id})
    await admin.dispose()


async def _seed_task(
    workspace_id: str,
    *,
    status: str,
    output: dict | None = None,
    task_type: str = "deepen_topic",
) -> tuple[UUID, UUID]:
    """建一条 run + 一条任务。

    ``task.wait`` 走的是 ``execute_tool``，所以要一条真 run —— ``tool_calls.run_id``
    是外键，审计不是可选项。
    """
    terminal = status in (TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED)
    async with privileged_worker_session() as session:
        run = AgentRun(
            workspace_id=UUID(workspace_id),
            agent_name="deepener",
            goal="为选题采集证据",
        )
        session.add(run)
        await session.flush()
        task = Task(
            workspace_id=UUID(workspace_id),
            task_type=task_type,
            status=status,
            input={},
            output=output,
            completed_at=datetime.now(UTC) if terminal else None,
        )
        session.add(task)
        await session.commit()
        return run.id, task.id


async def _wait(workspace_id: str, run_id: UUID, args: dict):
    """按真实路径调用：过 ``execute_tool``，含参数校验与 ``tool_calls`` 审计。"""
    async with privileged_worker_session() as session:
        ctx = AgentToolContext(
            session=session,
            workspace_id=UUID(workspace_id),
            user_id=uuid4(),
            run_id=run_id,
        )
        return await execute_tool(ctx, "task.wait", args)


async def test_returns_output_of_a_finished_task(workspaces) -> None:
    first, _ = workspaces
    run_id, task_id = await _seed_task(
        first, status=TaskStatus.SUCCEEDED, output={"evidence": [{"title": "某报告"}]}
    )

    result = await _wait(first, run_id, {"task_id": str(task_id)})

    assert result.ok
    assert result.data["status"] == "SUCCEEDED"
    assert result.data["output"] == {"evidence": [{"title": "某报告"}]}
    assert result.data["timed_out"] is False
    # 终态任务不该被等：等待时间应当接近零，而不是走满超时。
    assert result.data["waited_seconds"] < 1
    assert result.gaps == []


async def test_waits_until_the_task_finishes(workspaces) -> None:
    first, _ = workspaces
    run_id, task_id = await _seed_task(first, status=TaskStatus.RUNNING)

    async def finish() -> None:
        await asyncio.sleep(0.4)
        async with privileged_worker_session() as session:
            await session.execute(
                text("update tasks set status = 'SUCCEEDED', output = :out where id = :id"),
                {"id": str(task_id), "out": json.dumps({"ok": True})},
            )
            await session.commit()

    finisher = asyncio.create_task(finish())
    try:
        result = await _wait(
            first, run_id, {"task_id": str(task_id), "timeout_seconds": 10, "poll_ms": 200}
        )
    finally:
        await finisher

    assert result.data["status"] == "SUCCEEDED"
    assert result.data["timed_out"] is False
    # 真的等过：轮询必须看到「运行中 -> 完成」这个变化，而不是立刻返回。
    assert result.data["waited_seconds"] >= 0.3


async def test_timeout_is_reported_not_swallowed(workspaces) -> None:
    first, _ = workspaces
    run_id, task_id = await _seed_task(first, status=TaskStatus.RUNNING)

    result = await _wait(
        first, run_id, {"task_id": str(task_id), "timeout_seconds": 1, "poll_ms": 200}
    )

    assert result.ok
    # 关键：ok 为真但 coverage 是 partial。把「还没好」报成成功，模型就会
    # 拿着空产出继续写 —— 那比失败更难查。
    assert result.data["timed_out"] is True
    assert result.data["status"] == "RUNNING"
    assert result.coverage == "partial"
    assert any("超时" in gap for gap in result.gaps)


async def test_waiting_for_a_human_returns_immediately(workspaces) -> None:
    first, _ = workspaces
    run_id, task_id = await _seed_task(first, status=TaskStatus.WAITING)

    result = await _wait(
        first, run_id, {"task_id": str(task_id), "timeout_seconds": 10, "poll_ms": 200}
    )

    assert result.data["status"] == "WAITING"
    assert result.data["timed_out"] is False
    # WAITING 是「等机器」的反例：再等一年也不会自己变，而且人正在等它回话。
    assert result.data["waited_seconds"] < 1
    assert any("审批" in gap for gap in result.gaps)


async def test_cannot_wait_on_another_workspaces_task(workspaces) -> None:
    first, second = workspaces
    run_id, _ = await _seed_task(first, status=TaskStatus.SUCCEEDED, output={"ok": True})
    _, foreign_task = await _seed_task(second, status=TaskStatus.SUCCEEDED, output={"ok": True})

    result = await _wait(first, run_id, {"task_id": str(foreign_task)})

    assert result.ok is False
    assert "不属于当前工作区" in result.data["error"]


async def test_oversized_output_is_truncated_with_a_reason(workspaces) -> None:
    first, _ = workspaces
    run_id, task_id = await _seed_task(
        first, status=TaskStatus.SUCCEEDED, output={"docs": ["x" * 2000] * 6}
    )

    result = await _wait(first, run_id, {"task_id": str(task_id)})

    # 交给 registry 截断会变成 {"preview": ...}，结构全丢；所以在工具内先裁，
    # 并把剩下的键名和原始长度告诉模型。
    assert isinstance(result.data["output"], str)
    assert result.data["output_keys"] == ["docs"]
    assert result.data["output_truncated_chars"] > len(result.data["output"])
    assert any("字符" in gap for gap in result.gaps)
    assert result.truncated is False  # 不是 registry 兜底截的

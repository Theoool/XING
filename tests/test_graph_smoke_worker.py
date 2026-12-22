"""A5 冒烟竖切（端到端）：任务队列 → ``agent_smoke`` handler → 图 → 账本。

这是「平台接通了没有」的唯一验收口径：不是某个函数返回了什么，而是
一条真实的 task 走完 领取 → 执行 → 完成 之后，``agent_runs`` 与
``llm_calls`` 里各有一行、内容对得上。走 ``runner.claim_and_run`` 而不是直接
调 handler：handler 的租户绑定、租约、状态流转都在它里面。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.models.runtime import AgentRun, LlmCall
from xing.models.task import Task
from xing.worker import runner


@pytest.fixture
async def tenant():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'smoke-worker-test') returning id"
                ),
                {"email": f"smoke-worker-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('smoke-worker-test', :uid) returning id"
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
        await conn.execute(text("delete from users where id = :id"), {"id": user_id})
    await admin.dispose()
    await dispose_worker()


async def _add_task(ws: UUID, user: UUID, payload: dict) -> UUID:
    async with privileged_worker_session() as session:
        task = Task(workspace_id=ws, task_type="agent_smoke", input=payload, created_by=user)
        session.add(task)
        await session.commit()
        return task.id


async def test_agent_smoke_task_runs_end_to_end(tenant) -> None:
    ws, user = tenant
    task_id = await _add_task(ws, user, {"question": "冒烟：XING 的图能跑吗？"})

    outcome = await runner.claim_and_run(worker_id="w-smoke", workspace_id=ws)
    assert outcome is not None
    assert outcome.status == "SUCCEEDED", outcome.detail

    async with privileged_worker_session() as session:
        task = await session.get(Task, task_id)
    assert task is not None
    assert task.status == "SUCCEEDED"
    assert task.output is not None
    assert task.output["answer"]["answer"], "handler 的返回值应落进 tasks.output"

    async with privileged_worker_session() as session:
        runs = list(
            (await session.execute(select(AgentRun).where(AgentRun.workspace_id == ws))).scalars()
        )
    assert len(runs) == 1
    run = runs[0]
    assert run.agent_name == "smoke"
    assert run.task_id == task_id
    assert run.status == "SUCCEEDED"
    assert run.step_count == 1

    async with privileged_worker_session() as session:
        calls = list(
            (await session.execute(select(LlmCall).where(LlmCall.run_id == run.id))).scalars()
        )
    assert len(calls) == 1, "每次模型调用都必须有一行 llm_calls"
    assert calls[0].output_mode == "json_schema"
    assert calls[0].schema_id == "SmokeAnswer"
    assert calls[0].prompt_id == "xing/smoke"

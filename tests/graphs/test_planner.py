"""planner 图（D5）：Send 扇出三张子任务，依赖靠「补齐前綴」而不是顺序建。

service 用假的：只验「图真的扇出了三张、结果 id 收得齐、模型调用记了账」。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from langgraph.runtime import Runtime
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.graphs import planner as planner_graph
from xing.graphs.runtime import invoke_graph
from xing.graphs.state import GraphContext
from xing.models.runtime import AgentRun, LlmCall


@pytest.fixture
async def tenant():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'planner-graph-test') returning id"
                ),
                {"email": f"planner-graph-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('planner-graph-test', :uid) returning id"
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


class _FakePlanner:
    def __init__(self) -> None:
        self.steps: list[str] = []

    async def dispatch(self, step: str, plan: Any) -> dict[str, Any]:
        self.steps.append(step)
        assert plan.get("content_title"), "Send 载荷要带全量计划字段"
        return {"task_id": f"{step}-task"}

    def budget(self) -> dict[str, str]:
        return {"plan": "0.4", "research": "0.3", "write": "0.7", "review": "0.2"}


def test_fan_out_emits_one_send_per_step() -> None:
    sends = planner_graph.fan_out({"goal": "写一篇", "content_title": "标题"})
    assert len(sends) == 3
    assert sorted(send.arg["step"] for send in sends) == ["research", "review", "write"]
    assert all(send.node == "dispatch" for send in sends)
    assert all(send.arg["goal"] == "写一篇" for send in sends)


async def test_unknown_step_is_rejected() -> None:
    ctx = GraphContext(
        workspace_id=uuid4(), run_id=uuid4(), agent_name="planner", service=_FakePlanner()
    )
    with pytest.raises(NonRetryableError):
        await planner_graph.dispatch({"step": "deploy"}, Runtime(context=ctx))


async def test_planner_graph_fans_out_three_tasks_and_records_plan_call(tenant) -> None:
    ws, user = tenant
    service = _FakePlanner()
    out = await invoke_graph(
        planner_graph.PLANNER_GRAPH,
        agent_name=planner_graph.AGENT_NAME,
        workspace_id=ws,
        user_id=user,
        input={"goal": "写一篇关于 AI 基础设施成本的稿子"},
        goal="调度",
        max_steps=4,
        max_cost=Decimal("0.4"),
        service=service,
    )
    assert sorted(service.steps) == ["research", "review", "write"], "三张子任务要都扇到"
    result = out["result"]
    assert result["research_task_id"] == "research-task"
    assert result["write_task_id"] == "write-task"
    assert result["review_task_id"] == "review-task"
    assert result["budget"]["plan"] == "0.4"
    assert result["content_title"], "标题由 plan 节点写进结果"

    async with privileged_worker_session() as session:
        runs = list(
            (await session.execute(select(AgentRun).where(AgentRun.workspace_id == ws))).scalars()
        )
        run = runs[0]
        calls = list(
            (await session.execute(select(LlmCall).where(LlmCall.run_id == run.id))).scalars()
        )
    assert run.status == "SUCCEEDED"
    assert len(calls) == 1
    assert calls[0].purpose == "plan"
    assert calls[0].prompt_id == "xing/planner"
    assert calls[0].output_mode == "json_schema"

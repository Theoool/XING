"""图执行器的契约测试：预算、步数、账本收尾（规范 §8 / §10 / §15）。

不测「模型答得好不好」，只测四件推理不可靠、必须实测的事：

1. 金额不够时**在调用之前**就拒绝（``BudgetExceeded``），run 落 FAILED，没有调用行
2. 步数上限是原子的：第 N+1 次调用被拒（``StepBudgetExceeded``），已发生的调用仍有明细
3. token 预算被顶破时 run 落 FAILED（CHECK 是硬上限，明细行写不进去）
4. 模型调用失败也留 ``llm_calls`` 行，且预留被释放
5. 循环图一定停得下来（``recursion_limit`` 由 ``max_steps`` 决定）
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, TypedDict
from uuid import UUID, uuid4

import pytest
from langchain_core.messages import HumanMessage
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy import select

from xing.db.worker import bind_worker_tenant, privileged_worker_session
from xing.graphs.runtime import RECURSION_SLACK, build_config, invoke_graph
from xing.graphs.state import GraphContext
from xing.llm.ledger import (
    BudgetExceeded,
    LedgerCallback,
    RunSpec,
    StepBudgetExceeded,
    open_run,
)
from xing.models.runtime import AgentRun, AgentRunStatus, LlmCall, LlmCallStatus, LlmPurpose


@pytest.fixture
async def tenant():
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from xing.core.config import settings
    from xing.db.worker import dispose as dispose_worker

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'graph-runtime-test') returning id"
                ),
                {"email": f"graph-rt-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('graph-runtime-test', :uid) returning id"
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
    await dispose_worker()
    await admin.dispose()


class TwoState(TypedDict, total=False):
    text: str


async def _call_model(state: TwoState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    chat = runtime.context.model(LlmPurpose.GENERATE)
    message = await chat.llm.ainvoke([HumanMessage(content="说点什么")], config=chat.config())
    return {"text": str(message.content)}


def _two_call_graph() -> Any:
    graph = StateGraph(TwoState, context_schema=GraphContext)
    graph.add_node("first", _call_model)
    graph.add_node("second", _call_model)
    graph.add_edge(START, "first")
    graph.add_edge("first", "second")
    graph.add_edge("second", END)
    return graph.compile()


class LoopState(TypedDict, total=False):
    turns: int


async def _spin(state: LoopState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    return {"turns": int(state.get("turns") or 0) + 1}


def _always_again(state: LoopState) -> str:
    return "again"


def _loop_graph() -> Any:
    graph = StateGraph(LoopState, context_schema=GraphContext)
    graph.add_node("spin", _spin)
    graph.add_edge(START, "spin")
    graph.add_conditional_edges("spin", _always_again, {"again": "spin"})
    return graph.compile()


async def _runs(ws: UUID) -> list[AgentRun]:
    async with privileged_worker_session() as session:
        rows = await session.execute(select(AgentRun).where(AgentRun.workspace_id == ws))
        return list(rows.scalars().all())


async def _calls(run_id: UUID) -> list[LlmCall]:
    async with privileged_worker_session() as session:
        rows = await session.execute(
            select(LlmCall).where(LlmCall.run_id == run_id).order_by(LlmCall.call_seq)
        )
        return list(rows.scalars().all())


async def test_insufficient_budget_fails_before_calling(tenant) -> None:
    ws, user = tenant
    from xing.graphs.smoke import SMOKE_GRAPH

    with pytest.raises(BudgetExceeded):
        await invoke_graph(
            SMOKE_GRAPH,
            agent_name="smoke",
            workspace_id=ws,
            user_id=user,
            input={"question": "会超预算"},
            max_cost=Decimal("0.0000001"),
        )

    runs = await _runs(ws)
    assert len(runs) == 1
    run = runs[0]
    assert run.status == AgentRunStatus.FAILED
    assert (run.error or {}).get("code") == "BUDGET_EXCEEDED"
    assert await _calls(run.id) == [], "预算拒绝必须发生在调用之前"


async def test_step_budget_stops_the_second_call(tenant) -> None:
    ws, user = tenant
    with pytest.raises(StepBudgetExceeded):
        await invoke_graph(
            _two_call_graph(),
            agent_name="two_call",
            workspace_id=ws,
            user_id=user,
            input={},
            max_steps=1,
        )

    run = (await _runs(ws))[0]
    assert run.status == AgentRunStatus.FAILED
    assert run.step_count == 1
    calls = await _calls(run.id)
    assert len(calls) == 1, "被拒的那次不该产生调用行"
    assert calls[0].output_mode == "text", "裸 ainvoke 的档位是 text"


async def test_token_budget_overflow_fails_the_run(tenant) -> None:
    ws, user = tenant
    from xing.graphs.smoke import SMOKE_GRAPH

    with pytest.raises(BudgetExceeded):
        await invoke_graph(
            SMOKE_GRAPH,
            agent_name="smoke",
            workspace_id=ws,
            user_id=user,
            input={"question": "token 预算只有 1"},
            max_tokens=1,
        )
    run = (await _runs(ws))[0]
    assert run.status == AgentRunStatus.FAILED
    assert (run.error or {}).get("code") == "BUDGET_EXCEEDED"


async def test_loop_graph_is_stopped_by_recursion_limit(tenant) -> None:
    ws, user = tenant
    with pytest.raises(GraphRecursionError):
        await invoke_graph(
            _loop_graph(),
            agent_name="loop",
            workspace_id=ws,
            user_id=user,
            input={},
            max_steps=2,
        )
    run = (await _runs(ws))[0]
    assert run.status == AgentRunStatus.FAILED
    assert (run.error or {}).get("code") == "GraphRecursionError"


def test_recursion_limit_follows_max_steps() -> None:
    ctx = GraphContext(workspace_id=uuid4(), run_id=uuid4(), agent_name="x")
    config = build_config(ctx, task_type="check_opinion", max_steps=5)
    assert config["recursion_limit"] == 5 + RECURSION_SLACK
    assert config["run_name"] == "x"
    assert "check_opinion" in config["tags"]
    assert config["metadata"]["workspace_id"] == str(ctx.workspace_id)
    assert config["metadata"]["run_id"] == str(ctx.run_id)
    assert len(config["callbacks"]) == 1
    assert config["configurable"]["run_id"] == str(ctx.run_id)


async def test_failed_model_call_still_writes_a_ledger_row(tenant) -> None:
    ws, user = tenant
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        run_id = await open_run(
            RunSpec(workspace_id=ws, agent_name="probe", goal="失败也要记账", max_steps=3)
        )
        callback = LedgerCallback()
        call_id = uuid4()
        await callback.on_chat_model_start(
            {},
            [[HumanMessage(content="会炸的一次调用")]],
            run_id=call_id,
            metadata={
                "run_id": str(run_id),
                "workspace_id": str(ws),
                "xing_purpose": LlmPurpose.GENERATE,
                "xing_model": "stub-1",
                "xing_provider": "stub",
            },
        )
        await callback.on_llm_error(RuntimeError("供应商 502"), run_id=call_id)

    calls = await _calls(run_id)
    assert len(calls) == 1
    failed = calls[0]
    assert failed.status == LlmCallStatus.FAILED
    assert (failed.error or {}).get("code") == "RuntimeError"
    assert failed.cost == Decimal(0)
    assert failed.output_mode == "text"

    async with privileged_worker_session() as session:
        run = await session.get(AgentRun, run_id)
    assert run is not None
    assert run.reserved_cost == Decimal(0), "失败必须释放预留"
    assert run.step_count == 1

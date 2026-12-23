"""orchestrator 对话图（E1/E2/E3）：双节点循环、审批中断与恢复、流式事件、delegate。

全部走 stub 模型（conftest 把 LLM_PROVIDER 钉成 stub）：
- `StubChatModel` 绑了工具后先调第一个工具，看到 ToolMessage 就给文本答案 ——
  所以 agent↔tools 循环稳定在两步内收敛，事件顺序可以逐条断言。
"""

from __future__ import annotations

import operator
import sys
from decimal import Decimal
from typing import Annotated, Any, TypedDict
from uuid import UUID, uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import bind_worker_tenant, privileged_worker_session
from xing.db.worker import dispose as dispose_worker
from xing.graphs import orchestrator as orch
from xing.graphs.events import RunEvent
from xing.graphs.runtime import invoke_graph, stream_graph
from xing.graphs.state import GraphContext
from xing.graphs.tools.bridge import RegistryToolBridge
from xing.graphs.tools.delegate import DELEGATE_TOOL, DelegatingToolBridge, run_delegate
from xing.models.runtime import AgentApproval, AgentRun, LlmCall
from xing.models.task import Task
from xing.services import agent_approval_service


@pytest.fixture
async def tenant():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'orch-graph-test') returning id"
                ),
                {"email": f"orch-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('orch-graph-test', :uid) returning id"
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
        conv_id = (
            await conn.execute(
                text(
                    "insert into conversations (workspace_id, kind, title, created_by) "
                    "values (:ws, 'AGENT', 't', :uid) returning id"
                ),
                {"ws": ws_id, "uid": user_id},
            )
        ).scalar_one()
    yield ws_id, user_id, conv_id
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": ws_id})
        await conn.execute(text("delete from users where id = :id"), {"id": user_id})
    await admin.dispose()
    await dispose_worker()


def _tools() -> DelegatingToolBridge:
    return DelegatingToolBridge(RegistryToolBridge())


async def _runs(ws: UUID) -> list[AgentRun]:
    async with privileged_worker_session() as session:
        rows = await session.execute(select(AgentRun).where(AgentRun.workspace_id == ws))
        return list(rows.scalars().all())


# ---------------------------------------------------------------- 工具目录


def test_tool_catalog_exposes_sixteen_tools_and_is_write_gated() -> None:
    bridge = _tools()
    read_only = bridge.specs(allow_write=False)
    writable = bridge.specs(allow_write=True)
    assert len(read_only) == 12, "只读工具 12 个"
    assert len(writable) == 17, "12 只读 + 4 旧写工具 + agent.delegate"
    assert DELEGATE_TOOL in {spec.name for spec in writable}
    assert DELEGATE_TOOL not in {spec.name for spec in read_only}
    assert all(spec.side_effect == "read" for spec in read_only)


def test_langchain_tools_carry_pydantic_args_schema() -> None:
    from xing.graphs.tools import tools_for

    tools = tools_for(_tools(), allow_write=True)
    names = {tool.name for tool in tools}
    assert "task.create" in names and DELEGATE_TOOL in names
    create = next(tool for tool in tools if tool.name == "task.create")
    schema = create.args_schema.model_json_schema()
    assert "task_type" in schema["properties"]
    assert "task_type" in schema["required"]


# ---------------------------------------------------------------- E1 图


async def test_graph_runs_agent_tool_loop_and_writes_ledger(tenant, monkeypatch) -> None:
    ws, user, conv = tenant
    monkeypatch.setattr("xing.graphs.orchestrator.STUB_DETERMINISTIC", False)
    out = await invoke_graph(
        orch.ORCHESTRATOR_GRAPH,
        agent_name=orch.AGENT_NAME,
        workspace_id=ws,
        user_id=user,
        conversation_id=conv,
        input={"query": "今天做了什么？", "intent": "STATUS", "allow_write": False},
        goal="对话一轮",
        max_steps=orch.MAX_STEPS,
        max_cost=Decimal("0.5"),
        tools=_tools(),
    )
    assert out["answer"], "应该给出最终回答"
    assert out["tools_used"], "stub 模型会先调第一个工具"
    assert out["steps"] >= 2, "一步调工具，一步收尾"

    run = (await _runs(ws))[0]
    assert run.status == "SUCCEEDED"
    assert run.conversation_id == conv
    assert run.step_count == out["steps"], "步数 = 模型调用次数"

    async with privileged_worker_session() as session:
        calls = list(
            (await session.execute(select(LlmCall).where(LlmCall.run_id == run.id))).scalars()
        )
    assert len(calls) == out["steps"], "每次模型调用一行 llm_calls"
    assert all(call.purpose == "tool_decision" for call in calls)


def test_route_after_agent_picks_answer_or_tools() -> None:
    from langchain_core.messages import AIMessage

    read_call = AIMessage(
        content="",
        tool_calls=[{"name": "activity.read", "args": {}, "id": "c1", "type": "tool_call"}],
    )
    write_call = AIMessage(
        content="",
        tool_calls=[{"name": "task.create", "args": {}, "id": "c2", "type": "tool_call"}],
    )
    plain = AIMessage(content="直接回答")
    state = {"messages": [plain], "steps": 1, "write_tools": ["task.create"]}
    assert orch.route_after_agent(state) == "answer"
    # 只读工具直接执行
    assert orch.route_after_agent(state | {"messages": [read_call]}) == "tools"
    # 写工具 + 未批准 → 走审批
    assert orch.route_after_agent(state | {"messages": [write_call]}) == "approve"
    # 到步数上限：不再调工具，强制收尾
    assert orch.route_after_agent(state | {"steps": orch.MAX_STEPS}) == "answer"
    assert orch.route_after_approval({"approved": True}) == "tools"
    assert orch.route_after_approval({"approved": False}) == "answer"


async def test_write_tool_needs_approval_when_act_mode(tenant) -> None:
    ws, user, conv = tenant
    from langchain_core.messages import AIMessage

    call = AIMessage(
        content="",
        tool_calls=[
            {
                "name": DELEGATE_TOOL,
                "args": {"task_type": "write_content"},
                "id": "c1",
                "type": "tool_call",
            }
        ],
    )
    state = {
        "messages": [call],
        "steps": 1,
        "write_tools": ["task.create", DELEGATE_TOOL],
        "allow_write": True,
    }
    assert orch.route_after_agent(state) == "approve"
    assert orch.route_after_agent(state | {"approved": True}) == "tools"


# ---------------------------------------------------------------- E2 中断 / 恢复


class _PauseState(TypedDict, total=False):
    value: str
    ok: bool
    steps: Annotated[list[str], operator.add]


async def _pause_node(state: _PauseState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    from langgraph.types import interrupt

    decision = interrupt({"type": "approval_request", "question": "可以吗？"})
    return {"ok": bool(decision.get("approved")), "steps": ["paused"]}


async def _finish_node(state: _PauseState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    return {"steps": ["finished"]}


def _pause_graph() -> Any:
    graph = StateGraph(_PauseState, context_schema=GraphContext)
    graph.add_node("pause", _pause_node)
    graph.add_node("finish", _finish_node)
    graph.add_edge(START, "pause")
    graph.add_edge("pause", "finish")
    graph.add_edge("finish", END)
    return graph


async def test_interrupt_leaves_run_running_and_resume_finishes_it(tenant) -> None:
    ws, user, conv = tenant
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        saver = InMemorySaver()
        graph = _pause_graph().compile(checkpointer=saver)
        thread_id = str(conv)

        out = await invoke_graph(
            graph,
            agent_name="pause-test",
            workspace_id=ws,
            user_id=user,
            conversation_id=conv,
            thread_id=thread_id,
            input={"value": "hi"},
            goal="中断测试",
        )
        assert out.get("__interrupt__"), "图应停在 interrupt()"
        run = (await _runs(ws))[0]
        assert run.status == "RUNNING", "挂起的 run 不是终态，必须保持 RUNNING"

        # 人批准 → 从同一点恢复（Command(resume=...)），走完收尾
        from xing.llm.ledger import finish_run
        from xing.llm.observability import trace_metadata, trace_tags

        config = {
            "configurable": {"thread_id": thread_id},
            "run_name": "pause-test",
            "tags": trace_tags(agent_name="pause-test"),
            "metadata": trace_metadata(run_id=run.id, workspace_id=ws),
        }
        resumed = await graph.ainvoke(
            Command(resume={"approved": True}),
            config=config,
            context=GraphContext(workspace_id=ws, run_id=run.id, agent_name="pause-test"),
        )
        assert resumed["ok"] is True
        assert resumed["steps"] == ["paused", "finished"]
        await finish_run(run.id, output={"ok": True})
        async with privileged_worker_session() as session:
            refreshed = await session.get(AgentRun, run.id)
        assert refreshed is not None and refreshed.status == "SUCCEEDED"


async def test_approval_service_is_idempotent(tenant) -> None:
    ws, user, conv = tenant
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        run_id = await _runs(ws)
        run_id = None
        from xing.llm.ledger import RunSpec, open_run

        run_id = await open_run(RunSpec(workspace_id=ws, agent_name="a", goal="审批"))
        async with privileged_worker_session() as session:
            first = await agent_approval_service.open_pending(
                session,
                workspace_id=ws,
                run_id=run_id,
                thread_id=str(conv),
                payload={"calls": []},
            )
            again = await agent_approval_service.open_pending(
                session,
                workspace_id=ws,
                run_id=run_id,
                thread_id=str(conv),
                payload={"calls": []},
            )
        assert first == again, "节点重放不能建出第二张 PENDING 单"

        async with privileged_worker_session() as session:
            decided = await agent_approval_service.decide(
                session, workspace_id=ws, run_id=run_id, approved=True, user_id=user
            )
            assert decided is not None and decided.status == "APPROVED"
            # 再结一次：已有结论不被改写
            assert (
                await agent_approval_service.decide(
                    session, workspace_id=ws, run_id=run_id, approved=False, user_id=user
                )
                is None
            )
        async with privileged_worker_session() as session:
            rows = list(
                (await session.execute(select(AgentApproval).where(AgentApproval.run_id == run_id)))
                .scalars()
                .all()
            )
        assert len(rows) == 1 and rows[0].status == "APPROVED"


# ---------------------------------------------------------------- E3 流式 + delegate


async def test_stream_graph_maps_events_to_run_events(tenant) -> None:
    ws, user, conv = tenant
    events: list[RunEvent] = []
    async for event in stream_graph(
        orch.ORCHESTRATOR_GRAPH,
        agent_name=orch.AGENT_NAME,
        workspace_id=ws,
        user_id=user,
        conversation_id=conv,
        input={"query": "查一下今天的活动", "intent": "LOOKUP", "allow_write": False},
        goal="流式对话",
        max_steps=orch.MAX_STEPS,
        max_cost=Decimal("0.5"),
        tools=_tools(),
    ):
        events.append(event)

    kinds = [event.type for event in events]
    assert "tool" in kinds and "tool_result" in kinds
    assert "answer" in kinds and kinds[-1] == "done"
    assert kinds.index("tool") < kinds.index("tool_result") < kinds.index("answer")
    answer = next(event for event in events if event.type == "answer")
    assert answer.content
    assert all(event.run_id for event in events), "每条事件都带 run_id"

    run = (await _runs(ws))[0]
    assert run.status == "SUCCEEDED"
    assert run.conversation_id == conv


async def test_stream_graph_pauses_on_interrupt_with_approval_request(tenant) -> None:
    """写工具审批闸门：流里只发 approval_request（没有 done），run 保持 RUNNING 等 resume。"""
    ws, user, conv = tenant
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        saver = InMemorySaver()
        graph = _pause_graph().compile(checkpointer=saver)
        events: list[RunEvent] = []
        async for event in stream_graph(
            graph,
            agent_name="pause-stream-test",
            workspace_id=ws,
            user_id=user,
            conversation_id=conv,
            thread_id=str(conv),
            input={"value": "hi"},
            goal="中断流测试",
        ):
            events.append(event)

        kinds = [event.type for event in events]
        assert kinds == ["approval_request"], "挂起只发审批事件：不发 done、也不提前收尾"
        payload = events[0].payload or {}
        assert payload.get("type") == "approval_request"
        assert payload.get("question") == "可以吗？"

        runs = [row for row in await _runs(ws) if row.agent_name == "pause-stream-test"]
        assert runs and runs[0].status == "RUNNING", "挂起的 run 不是终态"

        # 批准 → 从挂起点继续跑完，由收尾方 finish_run（与 resume_chat 同口径）
        from xing.llm.ledger import finish_run

        resumed = await graph.ainvoke(
            Command(resume={"approved": True}),
            config={"configurable": {"thread_id": str(conv)}},
            context=GraphContext(
                workspace_id=ws,
                run_id=runs[0].id,
                agent_name="pause-stream-test",
                user_id=user,
                conversation_id=conv,
            ),
        )
        assert resumed["ok"] is True
        await finish_run(runs[0].id, output={"ok": True})
        async with privileged_worker_session() as session:
            refreshed = await session.get(AgentRun, runs[0].id)
        assert refreshed is not None and refreshed.status == "SUCCEEDED"


async def test_stream_graph_emits_ui_blocks_for_tool_results(tenant) -> None:
    """工具结果 → 白名单 ui 块：task.create 出 task_list，收尾出 sources；块在 answer 之前。"""
    ws, user, conv = tenant
    events: list[RunEvent] = []
    async for event in stream_graph(
        orch.ORCHESTRATOR_GRAPH,
        agent_name=orch.AGENT_NAME,
        workspace_id=ws,
        user_id=user,
        conversation_id=conv,
        input={"query": "写一篇关于选题的文章", "intent": "CREATE", "allow_write": True},
        goal="块流式对话",
        max_steps=orch.MAX_STEPS,
        max_cost=Decimal("0.5"),
        tools=_tools(),
    ):
        events.append(event)

    kinds = [event.type for event in events]
    assert "ui" in kinds
    blocks = [(event.payload or {})["block"] for event in events if event.type == "ui"]
    assert any(block.get("kind") == "task_list" for block in blocks)
    assert any(block.get("kind") == "sources" for block in blocks)
    assert all(block.get("v") == 1 for block in blocks)
    assert kinds.index("ui") < kinds.index("answer") and kinds[-1] == "done"


async def test_delegate_creates_task_with_parent_run(tenant) -> None:
    ws, user, conv = tenant
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        from xing.llm.ledger import RunSpec, open_run

        run_id = await open_run(RunSpec(workspace_id=ws, agent_name="orchestrator", goal="委派"))
        ctx = GraphContext(
            workspace_id=ws,
            run_id=run_id,
            agent_name="orchestrator",
            user_id=user,
            conversation_id=conv,
        )
        result = await run_delegate(
            ctx, {"task_type": "write_content", "input": {"brief": "写一篇"}}
        )
        assert result["ok"] is True
        task_id = UUID(result["data"]["task_id"])

        async with privileged_worker_session() as session:
            task = await session.get(Task, task_id)
        assert task is not None
        assert task.task_type == "write_content"
        assert task.input["parent_run_id"] == str(run_id), "子任务要记住父 run，成本才能一起看"
        assert task.agent_run_id == run_id

        # 白名单外的东西不能被委派
        denied = await run_delegate(ctx, {"task_type": "publish_external"})
        assert denied["ok"] is False


# ---------------------------------------------------------- service 层对话图


async def test_agent_service_send_message_uses_graph(tenant, monkeypatch) -> None:
    """对话走图，账本与落库都对得上。

    checkpointer 用 ``InMemorySaver``（同图同 thread_id 语义）：生产/CI 用
    Postgres 版，见下面那条 ``test_postgres_checkpointer_uses_migrated_tables``。
    """
    from xing.db.session import SessionLocal, bind_rls
    from xing.schemas.agent import AgentMessageCreate
    from xing.services import agent_service

    ws, user, conv = tenant
    monkeypatch.setattr("xing.graphs.orchestrator.STUB_DETERMINISTIC", False)
    monkeypatch.setattr(agent_service, "_TOOL_BRIDGE", _tools())

    async def _chat_graph() -> Any:
        return orch.build_graph(checkpointer=InMemorySaver())

    monkeypatch.setattr(orch, "chat_graph", _chat_graph)

    async with SessionLocal() as session:
        await bind_rls(session, user_id=user, workspace_id=ws)
        out = await agent_service.send_message(
            session,
            workspace_id=ws,
            conversation_id=conv,
            user_id=user,
            payload=AgentMessageCreate(content="今天做了什么？", mode="read"),
        )
    assert out.assistant_message.content, "图路径也要落一条助手消息"
    assert out.run_id is not None

    async with privileged_worker_session() as session:
        run = await session.get(AgentRun, out.run_id)
        calls = list(
            (await session.execute(select(LlmCall).where(LlmCall.run_id == out.run_id)))
            .scalars()
            .all()
        )
    assert run is not None and run.status == "SUCCEEDED"
    assert run.agent_name == "orchestrator"
    assert run.conversation_id == conv
    assert run.output and "answer" in run.output, "图路径的 output 带 answer / tools_used"
    assert calls, "对话的每次模型调用都要有 llm_calls 行"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="psycopg 的 async 连接在 Windows 的 ProactorEventLoop 上不可用（CI/Linux 生效）",
)
async def test_postgres_checkpointer_uses_migrated_tables(tenant) -> None:
    """E2 的 Postgres checkpointer：表在（迁移 0108）、版本行已预置、能读写。"""
    from xing.graphs.checkpointer import get_checkpointer, reset_checkpointer

    ws, user, conv = tenant
    saver = await get_checkpointer()
    try:
        graph = orch.build_graph(checkpointer=saver)
        ctx = GraphContext(
            workspace_id=ws,
            run_id=uuid4(),
            agent_name=orch.AGENT_NAME,
            user_id=user,
            conversation_id=conv,
            tools=_tools(),
        )
        assert ctx.tools is not None
        await invoke_graph(
            graph,
            agent_name=orch.AGENT_NAME,
            workspace_id=ws,
            user_id=user,
            conversation_id=conv,
            thread_id=str(conv),
            input={"query": "查一下今天", "intent": "LOOKUP", "allow_write": False},
            goal="checkpointer 落库",
            tools=_tools(),
        )
        async with privileged_worker_session() as session:
            count = (
                await session.execute(
                    text("select count(*) from checkpoints where thread_id = :t"),
                    {"t": str(conv)},
                )
            ).scalar_one()
        assert count > 0
        assert await saver.aget_tuple({"configurable": {"thread_id": str(conv)}}) is not None
    finally:
        await reset_checkpointer()


async def test_resume_run_completes_and_persists_assistant_message(tenant, monkeypatch) -> None:
    """E2 的 HTTP 入口（service 层）：批准 → 从挂起点恢复 → 落助手消息。"""
    from xing.db.session import SessionLocal, bind_rls
    from xing.llm.ledger import RunSpec, open_run
    from xing.models.conversation import ConversationMessage
    from xing.schemas.agent import AgentResumeCreate
    from xing.services import agent_service

    ws, user, conv = tenant
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        run_id = await open_run(
            RunSpec(
                workspace_id=ws,
                agent_name=orch.AGENT_NAME,
                goal="挂起的一轮",
                conversation_id=conv,
                created_by=user,
            )
        )

        async def _fake_resume(**kwargs: Any) -> dict[str, Any]:
            assert kwargs["approved"] is True
            assert kwargs["conversation_id"] == conv
            return {"answer": "已批准并执行", "citations": [{"type": "task", "id": "t1"}]}

        monkeypatch.setattr(orch, "resume_chat", _fake_resume)
        async with SessionLocal() as session:
            await bind_rls(session, user_id=user, workspace_id=ws)
            out = await agent_service.resume_run(
                session,
                workspace_id=ws,
                run_id=run_id,
                user_id=user,
                payload=AgentResumeCreate(approved=True),
            )
        assert out.status == "COMPLETED"
        assert out.answer == "已批准并执行"
        assert out.citations == [{"type": "task", "id": "t1"}]

        async with privileged_worker_session() as session:
            rows = list(
                (
                    await session.execute(
                        select(ConversationMessage).where(ConversationMessage.run_id == run_id)
                    )
                )
                .scalars()
                .all()
            )
        assert len(rows) == 1
        assert rows[0].content == "已批准并执行"
        assert rows[0].extra_metadata.get("resumed") is True


async def test_resume_run_reports_pending_when_paused_again(tenant, monkeypatch) -> None:
    """批准一条又撞上第二条的写工具：状态是 PENDING，不当成完成。"""
    from xing.db.session import SessionLocal, bind_rls
    from xing.llm.ledger import RunSpec, open_run
    from xing.schemas.agent import AgentResumeCreate
    from xing.services import agent_service

    ws, user, conv = tenant
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        run_id = await open_run(
            RunSpec(
                workspace_id=ws,
                agent_name=orch.AGENT_NAME,
                goal="又挂起",
                conversation_id=conv,
                created_by=user,
            )
        )

        async def _fake_resume(**kwargs: Any) -> dict[str, Any]:
            return {"__interrupt__": [{"value": {"type": "approval_request"}}]}

        monkeypatch.setattr(orch, "resume_chat", _fake_resume)
        async with SessionLocal() as session:
            await bind_rls(session, user_id=user, workspace_id=ws)
            out = await agent_service.resume_run(
                session,
                workspace_id=ws,
                run_id=run_id,
                user_id=user,
                payload=AgentResumeCreate(approved=False),
            )
        assert out.status == "PENDING"
        assert out.answer is None

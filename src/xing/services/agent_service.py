"""Agent conversation service.

Messages are persisted in the existing conversation tables (kind=AGENT). The
orchestrator owns the multi-step loop; this service owns the transaction,
message append and activity event.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.agents import orchestrator, router, run_notes
from xing.core.errors import ApiError
from xing.db.session import SessionLocal, bind_rls
from xing.db.worker import WorkerSession
from xing.graphs import orchestrator as orchestrator_graph
from xing.graphs.runtime import invoke_graph, stream_graph, use_langgraph
from xing.graphs.tools.delegate import DelegatingToolBridge
from xing.graphs.tools.legacy_bridge import LegacyToolBridge
from xing.models.conversation import (
    AGENT,
    ASSISTANT,
    OPEN,
    TEXT,
    USER,
    Conversation,
    ConversationMessage,
)
from xing.models.runtime import AgentRun
from xing.schemas.agent import (
    AgentConversationCreate,
    AgentInterruptCreate,
    AgentMessageCreate,
    AgentResumeCreate,
    AgentResumeOut,
    AgentRunNoteCreate,
    AgentRunNoteOut,
    AgentRunOut,
    AgentSendOut,
)
from xing.schemas.conversation import ConversationDetail, ConversationOut, MessageOut
from xing.services import activity_service, query_record_service

#: 对话在 ``agent_backend`` 开关里的 task_type 名字。
CHAT_TASK_TYPE = "agent_chat"

#: 对话图的工具桥：16 个旧注册表工具 + agent.delegate（E3）。
_TOOL_BRIDGE = DelegatingToolBridge(LegacyToolBridge())


def _graph_enabled() -> bool:
    """迁移期双轨：``AGENT_BACKEND='{"agent_chat": "langgraph"}'`` 才走图。"""
    return use_langgraph(CHAT_TASK_TYPE)


async def _graph_reply(
    *,
    workspace_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    query: str,
    intent: str,
    allow_write: bool,
) -> orchestrator.AgentReply:
    """一次对话轮次走 LangGraph：``invoke_graph`` 负责账本与租户，图负责流程。"""
    out = await invoke_graph(
        await orchestrator_graph.chat_graph(),
        agent_name=orchestrator_graph.AGENT_NAME,
        workspace_id=workspace_id,
        user_id=user_id,
        input={"query": query, "intent": intent, "allow_write": allow_write},
        goal=query[:300],
        conversation_id=conversation_id,
        thread_id=str(conversation_id),
        max_steps=orchestrator_graph.MAX_STEPS,
        max_cost=Decimal("0.5"),
        tools=_TOOL_BRIDGE,
    )
    return orchestrator.AgentReply(
        answer=str(out.get("answer") or ""),
        citations=list(out.get("citations") or []),
        run_id=UUID(str(out["run_id"])) if out.get("run_id") else None,
        intent=intent,
        steps=int(out.get("steps") or 0),
        tools=list(out.get("tools_used") or []),
    )


async def _stream_graph_message(
    *,
    workspace_id: UUID,
    conversation_id: UUID,
    user_id: UUID,
    payload: AgentMessageCreate,
) -> AsyncIterator[dict]:
    """SSE 版的图路径：``stream_graph`` 把节点事件翻成 ``RunEvent``，这里再翻成 SSE dict。"""
    async with SessionLocal() as session:
        await bind_rls(session, user_id=user_id, workspace_id=workspace_id)
        conversation = await _load(
            session, workspace_id=workspace_id, conversation_id=conversation_id
        )
        intent = router.classify(payload.content)
        user_message = ConversationMessage(
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            role=USER,
            kind=TEXT,
            content=payload.content,
            extra_metadata={"intent": intent.intent, "confidence": intent.confidence},
            created_by=user_id,
        )
        session.add(user_message)
        await session.flush()
        yield {"type": "intent", "intent": intent.intent, "confidence": intent.confidence}

        started = time.perf_counter()
        answer = ""
        citations: list[dict] = []
        run_id: str | None = None
        failed = False
        async for run_event in stream_graph(
            await orchestrator_graph.chat_graph(),
            agent_name=orchestrator_graph.AGENT_NAME,
            workspace_id=workspace_id,
            user_id=user_id,
            conversation_id=conversation_id,
            thread_id=str(conversation_id),
            input={
                "query": payload.content,
                "intent": intent.intent,
                "allow_write": payload.mode == "act",
            },
            goal=payload.content[:300],
            max_steps=orchestrator_graph.MAX_STEPS,
            max_cost=Decimal("0.5"),
            tools=_TOOL_BRIDGE,
        ):
            data = run_event.model_dump(exclude_none=True)
            if data.get("run_id"):
                run_id = str(data["run_id"])
            if run_event.type == "answer":
                answer = run_event.content or ""
                raw = (run_event.payload or {}).get("citations")
                citations = []
                if isinstance(raw, list):
                    citations = [item for item in raw if isinstance(item, dict)]
            elif run_event.type == "error":
                failed = True
            yield data
        if failed:
            return
        assistant = ConversationMessage(
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            role=ASSISTANT,
            kind=TEXT,
            content=answer,
            extra_metadata={
                "citations": citations,
                "intent": intent.intent,
                "run_id": run_id,
                "backend": "langgraph",
            },
            created_by=user_id,
            run_id=UUID(run_id) if run_id else None,
        )
        session.add(assistant)
        conversation.updated_at = datetime.now(UTC)
        if not conversation.title:
            conversation.title = payload.content[:30]
        await session.commit()
        await session.refresh(assistant)
        await queue_record_agent(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            conversation_id=conversation_id,
            content=payload.content,
            intent=intent.intent,
            citations=citations,
            user_message_id=user_message.id,
            latency_ms=int((time.perf_counter() - started) * 1000),
            run_id=run_id,
        )
        yield {
            "type": "done",
            "run_id": run_id,
            "intent": intent.intent,
            "message": _message_out(assistant).model_dump(mode="json"),
        }


async def queue_record_agent(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    content: str,
    intent: str,
    citations: list[dict],
    user_message_id: UUID,
    latency_ms: int,
    run_id: str | None,
) -> None:
    """消息落库后的两笔旁路记录：活动账本 + 查询记录（与旧路径同口径）。"""
    await activity_service.record(
        session,
        workspace_id=workspace_id,
        actor_id=user_id,
        source="AGENT",
        event_type="agent.asked",
        importance=2,
        entity_type="conversation_message",
        entity_id=user_message_id,
        agent_run_id=UUID(run_id) if run_id else None,
        payload={"intent": intent, "backend": "langgraph"},
        dedupe_key=f"agent:{user_message_id}",
    )
    await query_record_service.record(
        session,
        workspace_id=workspace_id,
        origin_type="AGENT",
        origin_id=conversation_id,
        actor_id=user_id,
        intent_text=content,
        scope={"type": "WORKSPACE", "ids": []},
        plan={"intent": intent},
        hits=[{"type": c.get("type"), "id": c.get("id")} for c in citations],
        latency_ms=latency_ms,
    )


def _message_out(message: ConversationMessage) -> MessageOut:
    return MessageOut.model_validate(message)


async def create_conversation(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: AgentConversationCreate,
) -> ConversationOut:
    conversation = Conversation(
        workspace_id=workspace_id,
        kind=AGENT,
        title=payload.title,
        status=OPEN,
        created_by=user_id,
    )
    session.add(conversation)
    await session.commit()
    await session.refresh(conversation)
    return ConversationOut.model_validate(conversation)


async def list_conversations(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 50
) -> list[ConversationOut]:
    rows = (
        (
            await session.execute(
                select(Conversation)
                .where(
                    Conversation.workspace_id == workspace_id,
                    Conversation.kind == AGENT,
                )
                .order_by(Conversation.updated_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [ConversationOut.model_validate(row) for row in rows]


async def get_conversation(
    session: AsyncSession, *, workspace_id: UUID, conversation_id: UUID
) -> ConversationDetail:
    conversation = await _load(session, workspace_id=workspace_id, conversation_id=conversation_id)
    messages = (
        (
            await session.execute(
                select(ConversationMessage)
                .where(
                    ConversationMessage.workspace_id == workspace_id,
                    ConversationMessage.conversation_id == conversation_id,
                )
                .order_by(ConversationMessage.created_at.asc(), ConversationMessage.id.asc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    return ConversationDetail(
        conversation=ConversationOut.model_validate(conversation),
        messages=[_message_out(message) for message in messages],
        has_more=False,
    )


async def _load(
    session: AsyncSession, *, workspace_id: UUID, conversation_id: UUID
) -> Conversation:
    conversation = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.workspace_id == workspace_id,
                Conversation.kind == AGENT,
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise ApiError(404, "CONVERSATION_NOT_FOUND", "Agent 对话不存在")
    return conversation


async def send_message(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    conversation_id: UUID,
    user_id: UUID,
    payload: AgentMessageCreate,
) -> AgentSendOut:
    conversation = await _load(session, workspace_id=workspace_id, conversation_id=conversation_id)
    intent = router.classify(payload.content)

    user_message = ConversationMessage(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        role=USER,
        kind=TEXT,
        content=payload.content,
        extra_metadata={"intent": intent.intent, "confidence": intent.confidence},
        created_by=user_id,
    )
    session.add(user_message)
    await session.flush()

    started = time.perf_counter()
    if _graph_enabled():
        reply = await _graph_reply(
            workspace_id=workspace_id,
            user_id=user_id,
            conversation_id=conversation_id,
            query=payload.content,
            intent=intent.intent,
            allow_write=payload.mode == "act",
        )
    else:
        reply = await orchestrator.run_agent(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            conversation_id=conversation_id,
            query=payload.content,
            intent=intent.intent,
            allow_write=payload.mode == "act",
        )

    assistant_message = ConversationMessage(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        role=ASSISTANT,
        kind=TEXT,
        content=reply.answer,
        extra_metadata={
            "citations": reply.citations,
            "intent": reply.intent,
            "tools": reply.tools,
            "run_id": str(reply.run_id) if reply.run_id else None,
        },
        created_by=user_id,
        run_id=reply.run_id,
    )
    session.add(assistant_message)
    conversation.updated_at = datetime.now(UTC)
    if not conversation.title:
        conversation.title = payload.content[:30]

    await activity_service.record(
        session,
        workspace_id=workspace_id,
        actor_id=user_id,
        source="AGENT",
        event_type="agent.asked",
        importance=2,
        entity_type="conversation_message",
        entity_id=user_message.id,
        agent_run_id=reply.run_id,
        payload={
            "intent": reply.intent,
            "tools": reply.tools,
            "steps": reply.steps,
        },
        dedupe_key=f"agent:{user_message.id}",
    )
    await query_record_service.record(
        session,
        workspace_id=workspace_id,
        origin_type="AGENT",
        origin_id=conversation_id,
        actor_id=user_id,
        intent_text=payload.content,
        scope={"type": "WORKSPACE", "ids": []},
        plan={"intent": reply.intent, "tools": reply.tools},
        hits=[
            {"type": citation.get("type"), "id": citation.get("id")} for citation in reply.citations
        ],
        latency_ms=int((time.perf_counter() - started) * 1000),
    )
    await session.commit()
    await session.refresh(user_message)
    await session.refresh(assistant_message)

    return AgentSendOut(
        user_message=_message_out(user_message),
        assistant_message=_message_out(assistant_message),
        run_id=reply.run_id,
        intent=reply.intent,
        steps=reply.steps,
        citations=reply.citations,
    )


async def resume_run(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    run_id: UUID,
    user_id: UUID,
    payload: AgentResumeCreate,
) -> AgentResumeOut:
    """批准/拒绝一次挂起的写工具审批，并从 ``interrupt()`` 处恢复对话图（规范 §12）。

    恢复走 ``Command(resume={"approved": ...})``；挂起时 run 没有被收尾（仍 RUNNING），
    恢复跑完才由 ``resume_chat`` 收尾。再撞到下一个写工具就再次挂起 —— 返回 ``PENDING``。
    """
    run = await session.get(AgentRun, run_id)
    if run is None or run.workspace_id != workspace_id:
        raise ApiError(404, "AGENT_RUN_NOT_FOUND", "执行记录不存在")
    if run.conversation_id is None:
        raise ApiError(409, "RUN_NOT_PAUSED", "这条执行没有可恢复的对话线程")
    out = await orchestrator_graph.resume_chat(
        run_id=run_id,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=run.conversation_id,
        approved=payload.approved,
    )
    pending = bool(out.get("__interrupt__"))
    answer = str(out.get("answer") or "") or None
    citations = list(out.get("citations") or [])
    if not pending and answer:
        message = ConversationMessage(
            workspace_id=workspace_id,
            conversation_id=run.conversation_id,
            role=ASSISTANT,
            kind=TEXT,
            content=answer,
            extra_metadata={
                "citations": citations,
                "resumed": True,
                "approved": payload.approved,
                "backend": "langgraph",
                "run_id": str(run_id),
            },
            created_by=user_id,
            run_id=run_id,
        )
        session.add(message)
        await session.commit()
    return AgentResumeOut(
        run_id=run_id,
        approved=payload.approved,
        status="PENDING" if pending else "COMPLETED",
        answer=answer,
        citations=citations,
    )

async def get_run(*, workspace_id: UUID, run_id: UUID) -> AgentRunOut:
    async with WorkerSession() as session:
        run = await session.get(AgentRun, run_id)
        if run is None or run.workspace_id != workspace_id:
            raise ApiError(404, "AGENT_RUN_NOT_FOUND", "执行记录不存在")
        return AgentRunOut(
            id=run.id,
            status=run.status,
            goal=run.goal,
            plan=run.plan,
            output=run.output,
            step_count=run.step_count,
            max_steps=run.max_steps,
            total_cost=float(run.total_cost),
            started_at=run.started_at,
            completed_at=run.completed_at,
        )


async def list_run_notes(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    run_id: UUID,
    limit: int = 50,
) -> list[AgentRunNoteOut]:
    notes = await run_notes.list_notes(
        session, workspace_id=workspace_id, run_id=run_id, limit=limit
    )
    return [AgentRunNoteOut.model_validate(note) for note in notes]


async def add_run_note(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    run_id: UUID,
    user_id: UUID,
    payload: AgentRunNoteCreate,
) -> AgentRunNoteOut:
    note = await run_notes.add_note(
        session,
        workspace_id=workspace_id,
        run_id=run_id,
        kind=payload.kind,
        content=payload.content,
        ref_id=payload.ref_id,
        pinned=payload.pinned,
        created_by=user_id,
    )
    return AgentRunNoteOut.model_validate(note)


async def interrupt_run(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    run_id: UUID,
    user_id: UUID,
    payload: AgentInterruptCreate,
) -> AgentRunNoteOut:
    return await add_run_note(
        session,
        workspace_id=workspace_id,
        run_id=run_id,
        user_id=user_id,
        payload=AgentRunNoteCreate(kind="INSTRUCTION", content=payload.instruction, pinned=True),
    )


async def stream_message(
    *,
    workspace_id: UUID,
    conversation_id: UUID,
    user_id: UUID,
    payload: AgentMessageCreate,
) -> AsyncIterator[dict]:
    """SSE-friendly generator. Opens its own RLS-bound session.

    Events: intent -> tool/tool_result* -> answer -> done / error.
    """
    if _graph_enabled():
        async for graph_event in _stream_graph_message(
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            user_id=user_id,
            payload=payload,
        ):
            yield graph_event
        return
    async with SessionLocal() as session:
        await bind_rls(session, user_id=user_id, workspace_id=workspace_id)
        await _load(session, workspace_id=workspace_id, conversation_id=conversation_id)
        intent = router.classify(payload.content)
        user_message = ConversationMessage(
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            role=USER,
            kind=TEXT,
            content=payload.content,
            extra_metadata={"intent": intent.intent, "confidence": intent.confidence},
            created_by=user_id,
        )
        session.add(user_message)
        await session.flush()

        queue: asyncio.Queue[dict | None] = asyncio.Queue()

        async def emit(event: dict) -> None:
            await queue.put(event)

        async def work() -> None:
            started = time.perf_counter()
            try:
                reply = await orchestrator.run_agent(
                    session,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    query=payload.content,
                    intent=intent.intent,
                    allow_write=payload.mode == "act",
                    emit=emit,
                )
                assistant_message = ConversationMessage(
                    workspace_id=workspace_id,
                    conversation_id=conversation_id,
                    role=ASSISTANT,
                    kind=TEXT,
                    content=reply.answer,
                    extra_metadata={
                        "citations": reply.citations,
                        "intent": reply.intent,
                        "tools": reply.tools,
                        "run_id": str(reply.run_id) if reply.run_id else None,
                    },
                    created_by=user_id,
                    run_id=reply.run_id,
                )
                session.add(assistant_message)
                conversation = await _load(
                    session, workspace_id=workspace_id, conversation_id=conversation_id
                )
                conversation.updated_at = datetime.now(UTC)
                if not conversation.title:
                    conversation.title = payload.content[:30]
                await activity_service.record(
                    session,
                    workspace_id=workspace_id,
                    actor_id=user_id,
                    source="AGENT",
                    event_type="agent.asked",
                    importance=2,
                    entity_type="conversation_message",
                    entity_id=user_message.id,
                    agent_run_id=reply.run_id,
                    payload={
                        "intent": reply.intent,
                        "tools": reply.tools,
                        "steps": reply.steps,
                    },
                    dedupe_key=f"agent:{user_message.id}",
                )
                await query_record_service.record(
                    session,
                    workspace_id=workspace_id,
                    origin_type="AGENT",
                    origin_id=conversation_id,
                    actor_id=user_id,
                    intent_text=payload.content,
                    scope={"type": "WORKSPACE", "ids": []},
                    plan={"intent": reply.intent, "tools": reply.tools},
                    hits=[
                        {"type": citation.get("type"), "id": citation.get("id")}
                        for citation in reply.citations
                    ],
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
                await session.commit()
                await session.refresh(assistant_message)
                await queue.put(
                    {
                        "type": "done",
                        "run_id": str(reply.run_id) if reply.run_id else None,
                        "intent": reply.intent,
                        "steps": reply.steps,
                        "message": _message_out(assistant_message).model_dump(mode="json"),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - stream errors are data
                await session.rollback()
                await queue.put({"type": "error", "message": str(exc)[:500]})
            finally:
                await queue.put(None)

        yield {"type": "intent", "intent": intent.intent, "confidence": intent.confidence}
        worker = asyncio.create_task(work())
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                yield event
            await worker
        finally:
            # 客户端断开（用户点「停止」/ 切走会话）时，生成器被关闭：把后台
            # worker 一起取消，否则模型还会继续跑完并落库 —— 既费钱又让
            # 「停止」变成只是不看它。
            if not worker.done():
                worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker


__all__ = [
    "add_run_note",
    "create_conversation",
    "get_conversation",
    "get_run",
    "interrupt_run",
    "list_conversations",
    "list_run_notes",
    "resume_run",
    "send_message",
    "stream_message",
]

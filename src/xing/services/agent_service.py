"""Agent conversation service.

Messages are persisted in the existing conversation tables (kind=AGENT). The
orchestrator owns the multi-step loop; this service owns the transaction,
message append and activity event.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.db.session import SessionLocal, bind_rls
from xing.db.transaction import commit_phase
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.graphs import orchestrator as orchestrator_graph
from xing.graphs.events import RunEvent
from xing.graphs.runtime import interrupt_payload, invoke_graph, stream_graph
from xing.graphs.tools.bridge import RegistryToolBridge
from xing.graphs.tools.delegate import DelegatingToolBridge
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
from xing.schemas.agent_ui import MAX_BLOCKS_PER_MESSAGE
from xing.schemas.conversation import ConversationDetail, ConversationOut, MessageOut
from xing.services import (
    activity_service,
    agent_notes_service,
    agent_router,
    query_record_service,
)

#: 对话图的工具桥：16 个旧注册表工具 + agent.delegate（E3）。
_TOOL_BRIDGE = DelegatingToolBridge(RegistryToolBridge())


@dataclass(slots=True)
class AgentReply:
    """一轮对话的结果（与旧 ``orchestrator.AgentReply`` 同形）。"""

    answer: str
    citations: list[dict[str, str]] = field(default_factory=list)
    run_id: UUID | None = None
    intent: str = "LOOKUP"
    steps: int = 0
    tools: list[str] = field(default_factory=list)


async def _graph_reply(
    *,
    workspace_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    query: str,
    intent: str,
    allow_write: bool,
) -> AgentReply:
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
    return AgentReply(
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
        intent = agent_router.classify(payload.content)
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
        await commit_phase(session)
        yield {"type": "intent", "intent": intent.intent, "confidence": intent.confidence}

        started = time.perf_counter()
        answer = ""
        citations: list[dict] = []
        blocks: list[dict] = []
        pending_approval = False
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
            if run_event.type == "done":
                # 收尾事件由本服务带上落库后的助手消息统一发，避免重复 done。
                continue
            data = _sse_event(run_event)
            if data is None:
                continue
            if data.get("run_id"):
                run_id = str(data["run_id"])
            if run_event.type == "answer":
                answer = run_event.content or ""
                raw = (run_event.payload or {}).get("citations")
                citations = []
                if isinstance(raw, list):
                    citations = [item for item in raw if isinstance(item, dict)]
            elif run_event.type == "ui":
                block = (run_event.payload or {}).get("block")
                if isinstance(block, dict):
                    blocks = _merge_blocks(blocks, [block])
            elif run_event.type == "approval_request":
                pending_approval = True
            elif run_event.type == "error":
                failed = True
            yield data
        if failed:
            return
        if pending_approval:
            # 挂在写工具审批闸门：这一轮还没有答案，不落助手消息（/runs/{id}/resume 收尾时才落）。
            return
        assistant = ConversationMessage(
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            role=ASSISTANT,
            kind=TEXT,
            content=answer,
            extra_metadata={
                "citations": citations,
                "blocks": blocks,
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
        await session.flush()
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


def _sse_event(event: RunEvent) -> dict[str, object] | None:
    """把内部 ``RunEvent`` 翻回前端 SSE 的稳定字典契约（``text`` / ``tool``）。"""
    payload = event.payload or {}
    if event.type == "tool":
        return {
            "type": "tool",
            "tool": event.name or "",
            "status": "running",
            "run_id": event.run_id,
        }
    if event.type == "tool_result":
        raw_count = payload.get("citations")
        count = int(raw_count) if isinstance(raw_count, (int, str)) else 0
        return {
            "type": "tool_result",
            "tool": event.name or "",
            "ok": bool(payload.get("ok")),
            "citations": count,
            "run_id": event.run_id,
        }
    if event.type == "delta":
        return {"type": "delta", "text": event.content or "", "run_id": event.run_id}
    if event.type == "answer":
        raw_citations = payload.get("citations")
        citations = list(raw_citations) if isinstance(raw_citations, list) else []
        return {
            "type": "answer",
            "text": event.content or "",
            "citations": citations,
            "run_id": event.run_id,
        }
    if event.type == "error":
        return {
            "type": "error",
            "code": event.code,
            "message": event.message or "",
            "run_id": event.run_id,
        }
    if event.type == "intent":
        return {"type": "intent", "intent": event.name or "", "run_id": event.run_id}
    if event.type == "ui":
        block = payload.get("block")
        if not isinstance(block, dict):
            return None
        return {"type": "ui", "block": block, "run_id": event.run_id}
    if event.type == "approval_request":
        raw_calls = payload.get("calls")
        return {
            "type": "approval_request",
            "run_id": str(payload.get("run_id") or event.run_id or ""),
            "calls": list(raw_calls) if isinstance(raw_calls, list) else [],
            "question": str(payload.get("question") or ""),
        }
    return None


def _merge_blocks(base: list[dict], extra: list[dict]) -> list[dict]:
    """同 id 覆盖、新 id 追加（同一块可能重发：审批卡 pending → approved）。"""
    out = list(base)
    index: dict[str, int] = {}
    for position, item in enumerate(out):
        bid = str(item.get("id") or "")
        if bid:
            index[bid] = position
    for block in extra:
        if not isinstance(block, dict):
            continue
        bid = str(block.get("id") or "")
        if bid and bid in index:
            out[index[bid]] = block
        elif bid:
            index[bid] = len(out)
            out.append(block)
        else:
            out.append(block)
    return out[:MAX_BLOCKS_PER_MESSAGE]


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
    await session.flush()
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
    intent = agent_router.classify(payload.content)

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
    reply = await _graph_reply(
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
    await session.flush()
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
    raw_blocks = out.get("ui_blocks")
    blocks = _merge_blocks(
        [],
        [item for item in raw_blocks if isinstance(item, dict)]
        if isinstance(raw_blocks, list)
        else [],
    )
    if not pending and answer:
        message = ConversationMessage(
            workspace_id=workspace_id,
            conversation_id=run.conversation_id,
            role=ASSISTANT,
            kind=TEXT,
            content=answer,
            extra_metadata={
                "citations": citations,
                "blocks": blocks,
                "resumed": True,
                "approved": payload.approved,
                "backend": "langgraph",
                "run_id": str(run_id),
            },
            created_by=user_id,
            run_id=run_id,
        )
        session.add(message)
        await session.flush()
    return AgentResumeOut(
        run_id=run_id,
        approved=payload.approved,
        status="PENDING" if pending else "COMPLETED",
        answer=answer,
        citations=citations,
        pending=interrupt_payload(out.get("__interrupt__")) if pending else None,
    )

async def get_run(*, workspace_id: UUID, run_id: UUID) -> AgentRunOut:
    with bind_worker_tenant(workspace_id=workspace_id):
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
    notes = await agent_notes_service.list_notes(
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
    note = await agent_notes_service.add_note(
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
    """SSE-friendly generator：对话图事件流（RunEvent → SSE dict）。

    Events: intent -> tool/tool_result* -> delta/answer -> done / error。
    """
    async for graph_event in _stream_graph_message(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        user_id=user_id,
        payload=payload,
    ):
        yield graph_event


__all__ = [
    "AgentReply",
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

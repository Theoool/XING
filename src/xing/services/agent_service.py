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
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.agents import orchestrator, router, run_notes
from xing.core.errors import ApiError
from xing.db.session import SessionLocal, bind_rls
from xing.db.worker import WorkerSession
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
    AgentRunNoteCreate,
    AgentRunNoteOut,
    AgentRunOut,
    AgentSendOut,
)
from xing.schemas.conversation import ConversationDetail, ConversationOut, MessageOut
from xing.services import activity_service, query_record_service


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
    conversation = await _load(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )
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

    started = time.perf_counter()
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
            {"type": citation.get("type"), "id": citation.get("id")}
            for citation in reply.citations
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
        payload=AgentRunNoteCreate(
            kind="INSTRUCTION", content=payload.instruction, pinned=True
        ),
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
    async with SessionLocal() as session:
        await bind_rls(session, user_id=user_id, workspace_id=workspace_id)
        await _load(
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
    "send_message",
    "stream_message",
]

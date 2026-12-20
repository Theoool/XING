"""Agent conversation endpoints."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from xing.api.deps import AgentUse, CurrentUserId, WorkspaceDb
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
from xing.schemas.conversation import ConversationDetail, ConversationOut
from xing.services import agent_service

router = APIRouter(prefix="/workspaces/{workspace_id}/agent", tags=["agent"])


@router.get(
    "/conversations",
    response_model=list[ConversationOut],
    summary="Agent 对话列表",
)
async def list_conversations(
    workspace_id: UUID,
    session: WorkspaceDb,
    _: AgentUse,
    limit: int = 50,
) -> list[ConversationOut]:
    return await agent_service.list_conversations(
        session, workspace_id=workspace_id, limit=limit
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetail,
    summary="Agent 对话详情",
)
async def get_conversation(
    workspace_id: UUID,
    conversation_id: UUID,
    session: WorkspaceDb,
    _: AgentUse,
) -> ConversationDetail:
    return await agent_service.get_conversation(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )


@router.post(
    "/conversations",
    response_model=ConversationOut,
    status_code=201,
    summary="创建 Agent 对话",
)
async def create_conversation(
    workspace_id: UUID,
    payload: AgentConversationCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: AgentUse,
) -> ConversationOut:
    return await agent_service.create_conversation(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=AgentSendOut,
    summary="发送消息并执行 Agent 循环",
)
async def send_message(
    workspace_id: UUID,
    conversation_id: UUID,
    payload: AgentMessageCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: AgentUse,
) -> AgentSendOut:
    return await agent_service.send_message(
        session,
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        user_id=user_id,
        payload=payload,
    )


@router.post(
    "/conversations/{conversation_id}/messages/stream",
    summary="发送消息并以 SSE 返回执行进度",
)
async def stream_message(
    workspace_id: UUID,
    conversation_id: UUID,
    payload: AgentMessageCreate,
    ctx: AgentUse,
) -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        async for event in agent_service.stream_message(
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            user_id=ctx.user_id,
            payload=payload,
        ):
            yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/runs/{run_id}/notes",
    response_model=list[AgentRunNoteOut],
    summary="查看 run 工作记忆",
    description="按 pinned、时间倒序返回。GAP / REJECTED / INSTRUCTION 是回喂模型的底稿。",
)
async def list_run_notes(
    workspace_id: UUID,
    run_id: UUID,
    session: WorkspaceDb,
    _: AgentUse,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[AgentRunNoteOut]:
    return await agent_service.list_run_notes(
        session, workspace_id=workspace_id, run_id=run_id, limit=limit
    )


@router.post(
    "/runs/{run_id}/notes",
    response_model=AgentRunNoteOut,
    status_code=201,
    summary="写一条 run 工作记忆",
    description="人可写 INSTRUCTION / REJECTED；工具自动写 GAP / DECISION。",
)
async def add_run_note(
    workspace_id: UUID,
    run_id: UUID,
    payload: AgentRunNoteCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: AgentUse,
) -> AgentRunNoteOut:
    return await agent_service.add_run_note(
        session,
        workspace_id=workspace_id,
        run_id=run_id,
        user_id=user_id,
        payload=payload,
    )


@router.post(
    "/runs/{run_id}/interrupt",
    response_model=AgentRunNoteOut,
    status_code=201,
    summary="中途插一句话",
    description="落成 pinned INSTRUCTION；运行中的下一次决策会读到它。",
)
async def interrupt_run(
    workspace_id: UUID,
    run_id: UUID,
    payload: AgentInterruptCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: AgentUse,
) -> AgentRunNoteOut:
    return await agent_service.interrupt_run(
        session,
        workspace_id=workspace_id,
        run_id=run_id,
        user_id=user_id,
        payload=payload,
    )


@router.post(
    "/runs/{run_id}/resume",
    response_model=AgentResumeOut,
    summary="批准/拒绝挂起的写操作并恢复执行",
    description=(
        "对话图在写工具前 interrupt() 挂起时，用这里把人做的裁决送回同一点继续。"
        "再撞到下一个写工具会再次挂起（status=PENDING）。"
    ),
)
async def resume_run(
    workspace_id: UUID,
    run_id: UUID,
    payload: AgentResumeCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: AgentUse,
) -> AgentResumeOut:
    return await agent_service.resume_run(
        session,
        workspace_id=workspace_id,
        run_id=run_id,
        user_id=user_id,
        payload=payload,
    )


@router.get("/runs/{run_id}", response_model=AgentRunOut, summary="查看执行详情")
async def get_run(
    workspace_id: UUID,
    run_id: UUID,
    _: AgentUse,
) -> AgentRunOut:
    return await agent_service.get_run(workspace_id=workspace_id, run_id=run_id)

"""Agent conversation endpoints."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from xing.api.deps import AgentUse, CurrentUserId, WorkspaceDb
from xing.schemas.agent import (
    AgentConversationCreate,
    AgentMessageCreate,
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


@router.get("/runs/{run_id}", response_model=AgentRunOut, summary="查看执行详情")
async def get_run(
    workspace_id: UUID,
    run_id: UUID,
    _: AgentUse,
) -> AgentRunOut:
    return await agent_service.get_run(workspace_id=workspace_id, run_id=run_id)

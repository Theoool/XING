"""ASK 对话接口：问内容、看引用、把回答保存为资产。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.schemas.ask import AskConversationCreate, AskMessageCreate, AskSendOut
from xing.schemas.asset import AssetOut
from xing.schemas.conversation import ConversationDetail, ConversationOut
from xing.services import ask_service

router = APIRouter(prefix="/workspaces/{workspace_id}/ask", tags=["ask"])


@router.post(
    "/conversations",
    response_model=ConversationOut,
    status_code=201,
    summary="创建 ASK 对话",
)
async def create_conversation(
    workspace_id: UUID,
    payload: AskConversationCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> ConversationOut:
    return await ask_service.create_conversation(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.get(
    "/conversations",
    response_model=list[ConversationOut],
    summary="ASK 对话列表",
)
async def list_conversations(
    workspace_id: UUID,
    session: WorkspaceDb,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ConversationOut]:
    return await ask_service.list_conversations(
        session, workspace_id=workspace_id, limit=limit
    )


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetail,
    summary="ASK 对话详情",
)
async def get_conversation(
    workspace_id: UUID, conversation_id: UUID, session: WorkspaceDb
) -> ConversationDetail:
    return await ask_service.get_conversation(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=AskSendOut,
    summary="发消息并得到带引用的回答",
)
async def send_message(
    workspace_id: UUID,
    conversation_id: UUID,
    payload: AskMessageCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AskSendOut:
    return await ask_service.send_message(
        session,
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        user_id=user_id,
        content=payload.content,
    )


@router.post(
    "/conversations/{conversation_id}/messages/stream",
    summary="发消息并以 SSE 流式返回回答",
    description=(
        "事件顺序：``citations`` → ``delta``* → ``done``；异常时以 ``error`` 结束。"
        "每帧形如 ``data: {json}`` 后跟空行。因为请求是 POST，浏览器原生 EventSource "
        "不适用，请用 fetch 读取流。"
    ),
)
async def stream_message(
    workspace_id: UUID,
    conversation_id: UUID,
    payload: AskMessageCreate,
    ctx: ContentWrite,
) -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        async for event in ask_service.stream_message(
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            user_id=ctx.user_id,
            content=payload.content,
        ):
            yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/save-as-asset",
    response_model=AssetOut,
    status_code=201,
    summary="把助手回答保存为资产",
)
async def save_answer_as_asset(
    workspace_id: UUID,
    conversation_id: UUID,
    message_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> AssetOut:
    return await ask_service.save_answer_as_asset(
        session,
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        message_id=message_id,
        user_id=user_id,
    )

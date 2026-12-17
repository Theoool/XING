"""对话与简报接口。

这一组端点是「先谈清楚写什么，再写」的服务端形态。两条纪律贯穿全部路径：

1. **读直接返回，写一律排队（聊天除外）**。生成简报、写正文、重写某段都要
   落库、计费、可能跑几十秒 —— 它们返回 202 + ``task_id``，前端订阅进度。
   聊天不产出资产，等一次模型调用的时间就是用户已经在等的时间，走队列只会
   多两个中间态。
2. **改 = 新增**。改简报是插一条新的 BRIEF 消息并把会话指针移过去，
   ``PATCH`` 只是 HTTP 语义上的就近选择。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.core.errors import ApiError
from xing.schemas.conversation import (
    BriefEdit,
    BriefGenerate,
    ConversationCreate,
    ConversationDetail,
    ConversationOut,
    ConversationUpdate,
    DraftRequest,
    MessageCreate,
    MessageOut,
    SegmentRewriteRequest,
    TaskRef,
)
from xing.services import conversation_service

router = APIRouter(prefix="/workspaces/{workspace_id}/conversations", tags=["conversations"])


# 要删除 禁止自己新建
@router.post(
    "",
    response_model=ConversationOut,
    status_code=201,
    summary="建会话",
    description=(
        "带 ``content_id`` = 对已有文章继续改；不带 = 从零聊一篇。"
        "两者共用同一个面板，所以只有一个端点。"
    ),
)
async def create_conversation(
    workspace_id: UUID,
    payload: ConversationCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ContentWrite,
) -> ConversationOut:
    return await conversation_service.create(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.get("", response_model=list[ConversationOut], summary="会话列表")
async def list_conversations(
    workspace_id: UUID,
    session: WorkspaceDb,
    content_id: Annotated[UUID | None, Query(description="按文章过滤")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[ConversationOut]:
    return await conversation_service.list_conversations(
        session, workspace_id=workspace_id, content_id=content_id, limit=limit
    )


@router.get(
    "/{conversation_id}",
    response_model=ConversationDetail,
    summary="会话详情",
    description=(
        "消息按时间升序返回（渲染顺序），分页游标向过去翻：``before=<message_id>``。"
        "``current_brief`` 冗余给一份，省掉前端在 messages 里按 id 找。"
    ),
)
async def get_conversation(
    workspace_id: UUID,
    conversation_id: UUID,
    session: WorkspaceDb,
    before: Annotated[UUID | None, Query(description="取比这条更早的消息")] = None,
) -> ConversationDetail:
    return await conversation_service.get_detail(
        session, workspace_id=workspace_id, conversation_id=conversation_id, before=before
    )


@router.patch("/{conversation_id}", response_model=ConversationOut, summary="改标题 / 归档")
async def update_conversation(
    workspace_id: UUID,
    conversation_id: UUID,
    payload: ConversationUpdate,
    session: WorkspaceDb,
    _perm: ContentWrite,
) -> ConversationOut:
    if payload.status is not None:
        return await conversation_service.archive(
            session, workspace_id=workspace_id, conversation_id=conversation_id
        )
    return await conversation_service.rename(
        session,
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        title=payload.title or "",
    )


@router.post(
    "/{conversation_id}/messages/stream",
    summary="发一条消息并以 SSE 流式返回回复",
    description=(
        "事件顺序：``delta``* → ``done``；异常时以 ``error`` 结束。"
        "意图是排动作（段落重写/整篇改写）时没有模型文本，直接以 ``done`` 收尾。"
        "每帧形如 ``data: {json}`` 后跟空行，请用 fetch 读取流。"
    ),
)
async def stream_message(
    workspace_id: UUID,
    conversation_id: UUID,
    payload: MessageCreate,
    ctx: ContentWrite,
) -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        async for event in conversation_service.stream_add_message(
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


@router.post(
    "/{conversation_id}/messages",
    response_model=list[MessageOut],
    status_code=201,
    summary="发一条消息",
    description=(
        "同步返回两条消息：用户那条和助手那条。助手失败不抛错 —— 会以 "
        "``kind=NOTICE`` 的一条消息留在对话里，用户能接着问。"
    ),
)
async def add_message(
    workspace_id: UUID,
    conversation_id: UUID,
    payload: MessageCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ContentWrite,
) -> list[MessageOut]:
    return await conversation_service.add_message(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation_id,
        payload=payload,
    )


@router.post(
    "/{conversation_id}/briefs",
    response_model=TaskRef,
    status_code=202,
    summary="生成简报",
    deprecated=True,
    description=(
        "已废弃：旧对话生产管线；现行链路为 `works` + `editorial` + `contents`。"
        "排一个 ``generate_brief`` 任务。同一状态下重复点只排一个 —— "
        "幂等键是「请求时最后一条消息」，简报产出后再点才是真正的重生成。"
    ),
)
async def enqueue_brief(
    workspace_id: UUID,
    conversation_id: UUID,
    payload: BriefGenerate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ContentWrite,
) -> TaskRef:
    return await conversation_service.enqueue_brief(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation_id,
        payload=payload,
    )


@router.patch(
    "/{conversation_id}/brief",
    response_model=MessageOut,
    summary="改简报",
    deprecated=True,
    description=(
        "已废弃：旧对话生产管线；现行链路为 `works` + `editorial` + `contents`。"
        "插一条新的 BRIEF 消息并把会话指针移过去。旧的那份仍然在对话里。"
    ),
)
async def edit_brief(
    workspace_id: UUID,
    conversation_id: UUID,
    payload: BriefEdit,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ContentWrite,
) -> MessageOut:
    return await conversation_service.edit_brief(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation_id,
        payload=payload,
    )


@router.post(
    "/{conversation_id}/drafts",
    response_model=TaskRef,
    status_code=202,
    summary="按简报写正文",
    deprecated=True,
    description=(
        "已废弃：旧对话生产管线；现行链路为 `works` + `editorial` + `contents`。"
        "排一个 ``write_content`` 任务，``brief_doc`` 整个进任务入参。"
        "同一份简报重复点只产一版；改了简报自然是新任务。"
    ),
)
async def enqueue_draft(
    workspace_id: UUID,
    conversation_id: UUID,
    payload: DraftRequest,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ContentWrite,
) -> TaskRef:
    return await conversation_service.enqueue_draft(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation_id,
        payload=payload,
    )


@router.post(
    "/{conversation_id}/segments/{index}/rewrite",
    response_model=TaskRef,
    status_code=202,
    summary="重写第 N 段",
    description=(
        "排一个 ``rewrite_segment`` 任务。``segment_hash`` 由客户端从当前版本回传 —— "
        "不匹配说明别人刚存了新稿，任务会以 ``SEGMENT_DRIFT`` 失败，前端刷新即可。"
    ),
)
async def rewrite_segment(
    workspace_id: UUID,
    conversation_id: UUID,
    index: int,
    payload: SegmentRewriteRequest,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _perm: ContentWrite,
) -> TaskRef:
    if payload.segment_index != index:
        # 路径与包体两处都能指定下标时必须一致，否则「改第 3 段」会变成
        # 一次看路径、一次看包体的隔空对话，而错误只在日志里可见。
        raise ApiError(422, "SEGMENT_INDEX_MISMATCH", "路径里的下标与请求体不一致")
    return await conversation_service.enqueue_segment_rewrite(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation_id,
        payload=payload,
    )

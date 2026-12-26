"""作品聚合与事件流（HTTP 入口）。

作品不是第四张业务表：它是 editorial_run + topic + content 的聚合视图。
读模型与写库都在 ``xing.services.works_service``；这里只做 HTTP 参数校验、
SSE 帧格式与响应。

SSE 由写入方在事务提交后发布 Redis Pub/Sub 失效通知；每个连接只在收到
信号时用短会话重算一次快照，其余时间仅发送 heartbeat。
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from xing.api.deps import ContentWrite, WorkspaceCtx, WorkspaceDb
from xing.core import realtime
from xing.services import works_service

router = APIRouter(prefix="/workspaces/{workspace_id}/works", tags=["works"])


class WorkCancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


def _sse(event: str, payload: dict) -> str:
    data = json.dumps(payload, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {data}\n\n"


@router.get("", summary="作品列表（聚合）")
async def list_works(workspace_id: UUID, session: WorkspaceDb) -> list[dict]:
    return await works_service.list_works(session, workspace_id=workspace_id, limit=100)


@router.get("/{work_id}", summary="作品详情（聚合）")
async def get_work(workspace_id: UUID, work_id: UUID, session: WorkspaceDb) -> dict:
    return await works_service.get_work_detail(
        session, workspace_id=workspace_id, work_id=work_id
    )


@router.post("/{work_id}/cancel", summary="中断作品")
async def cancel_work(
    workspace_id: UUID,
    work_id: UUID,
    payload: WorkCancelIn,
    session: WorkspaceDb,
    ctx: ContentWrite,
) -> dict:
    return await works_service.cancel_work(
        session,
        workspace_id=workspace_id,
        work_id=work_id,
        reason=payload.reason,
        user_id=ctx.user_id,
    )


@router.post("/{work_id}/restart", summary="重新开始作品")
async def restart_work(
    workspace_id: UUID,
    work_id: UUID,
    session: WorkspaceDb,
    ctx: ContentWrite,
) -> dict:
    return await works_service.restart_work(
        session, workspace_id=workspace_id, work_id=work_id, user_id=ctx.user_id
    )


@router.get("/{work_id}/events", summary="作品事件流（SSE）")
async def stream_work(workspace_id: UUID, work_id: UUID, ctx: WorkspaceCtx) -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        last_signature = None
        async with contextlib.aclosing(
            realtime.watch(workspace_id, work_id=str(work_id))
        ) as signals:
            async for signal in signals:
                if signal == "heartbeat":
                    yield "event: heartbeat\ndata: {}\n\n"
                    continue
                try:
                    payload, signature, done = await works_service.work_snapshot(
                        workspace_id, user_id=ctx.user_id, work_id=work_id
                    )
                except Exception as exc:  # noqa: BLE001 - 流里的错误也是事件
                    yield _sse("error", {"message": str(exc)[:500]})
                    return

                if last_signature is None:
                    yield _sse("snapshot", payload)
                elif signature != last_signature:
                    yield _sse("stage", payload)
                last_signature = signature
                if done:
                    yield _sse("done", payload)
                    return

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

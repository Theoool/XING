"""统一工作流交互接口：快照、SSE 事件、单步详情与动作。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from xing.api.deps import WorkspaceCtx, WorkspaceDb
from xing.db.session import SessionLocal, bind_rls
from xing.schemas.workflow import (
    WorkflowActionOut,
    WorkflowActionRequest,
    WorkflowCreate,
    WorkflowSnapshot,
    WorkflowStepDetail,
)
from xing.services import workflow_service

router = APIRouter(prefix="/workspaces/{workspace_id}/workflows", tags=["workflows"])

_TERMINAL = ("DONE", "FAILED", "CANCELLED", "REJECTED")


def _sse(
    event: str, payload: dict, *, event_id: str | None = None, retry: int | None = None
) -> str:
    lines: list[str] = []
    if event_id:
        lines.append(f"id: {event_id}")
    if retry:
        lines.append(f"retry: {retry}")
    lines.append(f"event: {event}")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    lines.append(f"data: {data}")
    return "\n".join(lines) + "\n\n"


@router.post("", response_model=WorkflowActionOut, status_code=201, summary="创建选题工作流")
async def create_workflow(
    workspace_id: UUID,
    payload: WorkflowCreate,
    session: WorkspaceDb,
    ctx: WorkspaceCtx,
) -> WorkflowActionOut:
    return await workflow_service.create_discovery(
        session,
        workspace_id=workspace_id,
        user_id=ctx.user_id,
        role=ctx.role,
        payload=payload,
    )


@router.get("/{workflow_ref}", response_model=WorkflowSnapshot, summary="工作流快照")
async def get_workflow(
    workspace_id: UUID,
    workflow_ref: str,
    session: WorkspaceDb,
    ctx: WorkspaceCtx,
) -> WorkflowSnapshot:
    return await workflow_service.get_snapshot(
        session, workspace_id=workspace_id, workflow_ref=workflow_ref, role=ctx.role
    )


@router.get(
    "/{workflow_ref}/steps/{step_key}",
    response_model=WorkflowStepDetail,
    summary="工作流单步详情",
)
async def get_workflow_step(
    workspace_id: UUID,
    workflow_ref: str,
    step_key: str,
    session: WorkspaceDb,
    ctx: WorkspaceCtx,
) -> WorkflowStepDetail:
    return await workflow_service.get_step_detail(
        session,
        workspace_id=workspace_id,
        workflow_ref=workflow_ref,
        step_key=step_key,
        role=ctx.role,
    )


@router.post(
    "/{workflow_ref}/actions",
    response_model=WorkflowActionOut,
    summary="执行工作流动作",
)
async def perform_workflow_action(
    workspace_id: UUID,
    workflow_ref: str,
    payload: WorkflowActionRequest,
    session: WorkspaceDb,
    ctx: WorkspaceCtx,
) -> WorkflowActionOut:
    return await workflow_service.perform_action(
        session,
        workspace_id=workspace_id,
        user_id=ctx.user_id,
        role=ctx.role,
        workflow_ref=workflow_ref,
        payload=payload,
    )


@router.get("/{workflow_ref}/events", summary="工作流事件流（SSE）")
async def stream_workflow(
    workspace_id: UUID,
    workflow_ref: str,
    ctx: WorkspaceCtx,
) -> StreamingResponse:
    # 先用一个短会话验证存在性/租户归属；不要把请求级 Session 一直握在 SSE 上。
    async with SessionLocal() as probe:
        await bind_rls(probe, user_id=ctx.user_id, workspace_id=workspace_id)
        await workflow_service.get_snapshot(
            probe, workspace_id=workspace_id, workflow_ref=workflow_ref, role=ctx.role
        )

    async def events() -> AsyncIterator[str]:
        last_signature: str | None = None
        heartbeat_ticks = 0
        for _ in range(1800):  # 最长 30 分钟；页面关闭由客户端 abort 断开
            try:
                async with SessionLocal() as session:
                    await bind_rls(session, user_id=ctx.user_id, workspace_id=workspace_id)
                    snapshot = await workflow_service.get_snapshot(
                        session,
                        workspace_id=workspace_id,
                        workflow_ref=workflow_ref,
                        role=ctx.role,
                    )
            except Exception as exc:  # noqa: BLE001 - 流里的错误也是事件
                yield _sse("error", {"message": str(exc)[:500]})
                return

            signature = workflow_service.snapshot_signature(snapshot)
            payload = snapshot.model_dump(mode="json")
            if last_signature is None:
                yield _sse("snapshot", payload, event_id=signature, retry=2000)
                last_signature = signature
            elif signature != last_signature:
                yield _sse("update", payload, event_id=signature)
                last_signature = signature

            if snapshot.status in _TERMINAL:
                yield _sse("done", payload, event_id=signature)
                return

            heartbeat_ticks += 1
            if heartbeat_ticks >= 15:
                heartbeat_ticks = 0
                yield "event: heartbeat\ndata: {}\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


__all__ = ["router"]

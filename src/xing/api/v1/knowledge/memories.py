"""Memory CRUD and recall endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from xing.api.deps import CurrentUserId, MemoryRead, MemoryWrite, WorkspaceDb
from xing.schemas.memory import (
    MemoryCreate,
    MemoryFeedbackIn,
    MemoryHit,
    MemoryOut,
    MemorySearchIn,
    MemoryUpdate,
)
from xing.services import memory_graph_service, memory_service

router = APIRouter(prefix="/workspaces/{workspace_id}/memories", tags=["memories"])


@router.get("", response_model=list[MemoryOut], summary="记忆列表")
async def list_memories(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: MemoryRead,
    scope: Annotated[str | None, Query()] = None,
    kind: Annotated[str | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[MemoryOut]:
    return await memory_service.list_memories(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        scope=scope,
        kind=kind,
        status=status_filter,
        limit=limit,
    )


@router.post("", response_model=MemoryOut, status_code=201, summary="记住一条事实")
async def create_memory(
    workspace_id: UUID,
    payload: MemoryCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: MemoryWrite,
) -> MemoryOut:
    return await memory_service.remember(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=payload,
        explicit=True,
    )


@router.get("/graph", summary="记忆图谱（节点/边）")
async def memory_graph(
    workspace_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: MemoryRead,
) -> dict:
    return await memory_graph_service.export_graph(
        session, workspace_id=workspace_id, user_id=user_id
    )


@router.post("/search", response_model=list[MemoryHit], summary="记忆混合检索")
async def search_memories(
    workspace_id: UUID,
    payload: MemorySearchIn,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: MemoryRead,
) -> list[MemoryHit]:
    return await memory_service.recall(
        session, workspace_id=workspace_id, user_id=user_id, payload=payload
    )


@router.patch("/{memory_id}", response_model=MemoryOut, summary="修改记忆（产生新版本）")
async def update_memory(
    workspace_id: UUID,
    memory_id: UUID,
    payload: MemoryUpdate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: MemoryWrite,
) -> MemoryOut:
    return await memory_service.update_memory(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        memory_id=memory_id,
        payload=payload,
    )


@router.delete("/{memory_id}", status_code=204, summary="删除记忆（软删除）")
async def delete_memory(
    workspace_id: UUID,
    memory_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: MemoryWrite,
) -> Response:
    await memory_service.forget(
        session, workspace_id=workspace_id, user_id=user_id, memory_id=memory_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{memory_id}/feedback", response_model=MemoryOut, summary="记忆反馈")
async def memory_feedback(
    workspace_id: UUID,
    memory_id: UUID,
    payload: MemoryFeedbackIn,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: MemoryWrite,
) -> MemoryOut:
    return await memory_service.feedback(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        memory_id=memory_id,
        useful=payload.useful,
    )

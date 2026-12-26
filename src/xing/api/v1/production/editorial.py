"""Editorial runs：一篇作品走到哪、下一步做什么（HTTP 入口）。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.schemas.editorial import (
    EditorialAdvanceOut,
    EditorialRunCreate,
    EditorialRunOut,
)
from xing.services import editorial_projection, editorial_service

router = APIRouter(prefix="/workspaces/{workspace_id}/editorial", tags=["editorial"])


@router.post("/runs", response_model=EditorialAdvanceOut, status_code=201, summary="开一条流程")
async def create_run(
    workspace_id: UUID,
    payload: EditorialRunCreate,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> EditorialAdvanceOut:
    run, decision, task_id = await editorial_service.create_run(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        topic_id=payload.topic_id,
        content_id=payload.content_id,
        max_chars=payload.max_chars,
        content_type=payload.content_type,
    )
    return EditorialAdvanceOut(
        run=await editorial_projection.run_out(session, run),
        action=decision.action,
        task_id=task_id,
    )


@router.get("/runs", response_model=list[EditorialRunOut], summary="流程列表")
async def list_runs(
    workspace_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> list[EditorialRunOut]:
    runs = await editorial_service.list_runs(session, workspace_id=workspace_id)
    return [await editorial_projection.run_out(session, run) for run in runs]


@router.get("/runs/{run_id}", response_model=EditorialRunOut, summary="流程详情")
async def get_run(
    workspace_id: UUID,
    run_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> EditorialRunOut:
    run = await editorial_service.get_run(session, workspace_id=workspace_id, run_id=run_id)
    return await editorial_projection.run_out(session, run)


@router.post(
    "/runs/{run_id}/advance",
    response_model=EditorialAdvanceOut,
    summary="执行下一步建议",
)
async def advance(
    workspace_id: UUID,
    run_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> EditorialAdvanceOut:
    run, decision, task_id = await editorial_service.advance(
        session, workspace_id=workspace_id, user_id=user_id, run_id=run_id
    )
    return EditorialAdvanceOut(
        run=await editorial_projection.run_out(session, run),
        action=decision.action,
        task_id=task_id,
    )

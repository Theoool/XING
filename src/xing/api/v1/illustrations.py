"""成稿配图接口：策划、读取、重跑、选择、调整。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.schemas.conversation import TaskRef
from xing.schemas.media import (
    IllustrationListOut,
    IllustrationRunIn,
    IllustrationSelectOut,
    IllustrationSlotOut,
    IllustrationSlotPatch,
)
from xing.services import illustration_export_service, illustration_service

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["illustrations"])


@router.get(
    "/contents/{content_id}/illustrations/export",
    summary="导出配图 ZIP",
    response_class=Response,
)
async def export_illustrated_content(
    workspace_id: UUID,
    content_id: UUID,
    session: WorkspaceDb,
    version_number: Annotated[int | None, Query(ge=1)] = None,
) -> Response:
    _, payload = await illustration_export_service.export_zip(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        version_number=version_number,
    )
    return Response(
        content=payload,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="illustrated.zip"'},
    )


@router.post(
    "/contents/{content_id}/illustrations/run",
    response_model=TaskRef,
    status_code=202,
    summary="为成稿生成配图方案",
)
async def run_illustrations(
    workspace_id: UUID,
    content_id: UUID,
    payload: IllustrationRunIn,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> TaskRef:
    return await illustration_service.enqueue_run(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        content_id=content_id,
        payload=payload,
    )


@router.get(
    "/contents/{content_id}/illustrations",
    response_model=IllustrationListOut,
    summary="读取成稿配图",
)
async def list_illustrations(
    workspace_id: UUID,
    content_id: UUID,
    session: WorkspaceDb,
    version_number: Annotated[int | None, Query(ge=1)] = None,
) -> IllustrationListOut:
    return await illustration_service.list_illustrations(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        version_number=version_number,
    )


@router.post(
    "/illustration-slots/{slot_id}/rerun",
    response_model=TaskRef,
    status_code=202,
    summary="重新为单个槽位找图",
)
async def rerun_slot(
    workspace_id: UUID,
    slot_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
    instruction: Annotated[str | None, Query(max_length=500)] = None,
) -> TaskRef:
    return await illustration_service.enqueue_slot_rerun(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        slot_id=slot_id,
        instruction=instruction,
    )


@router.patch(
    "/illustration-slots/{slot_id}",
    response_model=IllustrationSlotOut,
    summary="调整配图槽位",
)
async def patch_slot(
    workspace_id: UUID,
    slot_id: UUID,
    payload: IllustrationSlotPatch,
    session: WorkspaceDb,
    _: ContentWrite,
) -> IllustrationSlotOut:
    result = await illustration_service.patch_slot(
        session, workspace_id=workspace_id, slot_id=slot_id, payload=payload
    )
    await session.commit()
    return result


@router.post(
    "/illustration-candidates/{candidate_id}/select",
    response_model=IllustrationSelectOut,
    summary="选中候选图",
)
async def select_candidate(
    workspace_id: UUID,
    candidate_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> IllustrationSelectOut:
    result = await illustration_service.select_candidate(
        session, workspace_id=workspace_id, candidate_id=candidate_id
    )
    await session.commit()
    return result


@router.post(
    "/illustration-candidates/{candidate_id}/reject",
    response_model=IllustrationSelectOut,
    summary="拒绝候选图",
)
async def reject_candidate(
    workspace_id: UUID,
    candidate_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> IllustrationSelectOut:
    result = await illustration_service.reject_candidate(
        session, workspace_id=workspace_id, candidate_id=candidate_id
    )
    await session.commit()
    return result

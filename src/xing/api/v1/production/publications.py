"""发布登记与表现录入接口。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.schemas.production import (
    MetricsRecord,
    PerformanceSnapshotOut,
    PublicationOut,
    PublicationRegister,
)
from xing.services import publication_service

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["publications"])


@router.post(
    "/contents/{content_id}/publish",
    response_model=PublicationOut,
    status_code=201,
    summary="登记发布",
    description="写 production + publication + 活动事件。不需要新表。",
)
async def register_publication(
    workspace_id: UUID,
    content_id: UUID,
    payload: PublicationRegister,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> PublicationOut:
    return await publication_service.register_publication(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        user_id=user_id,
        payload=payload,
    )


@router.post(
    "/publications/{publication_id}/metrics",
    response_model=PerformanceSnapshotOut,
    summary="录入表现指标",
    description="按 (publication_id, age_bucket) UPSERT；重复录入是覆盖，不是追加。",
)
async def record_metrics(
    workspace_id: UUID,
    publication_id: UUID,
    payload: MetricsRecord,
    session: WorkspaceDb,
    _: ContentWrite,
) -> PerformanceSnapshotOut:
    return await publication_service.record_metrics(
        session, workspace_id=workspace_id, publication_id=publication_id, payload=payload
    )


@router.get(
    "/contents/{content_id}/publications",
    response_model=list[PublicationOut],
    summary="内容的发布记录",
    description="按登记时间倒序返回这篇内容在各平台的发布记录。",
)
async def list_publications(
    workspace_id: UUID,
    content_id: UUID,
    session: WorkspaceDb,
    limit: int = Query(default=50, ge=1, le=100),
) -> list[PublicationOut]:
    return await publication_service.list_publications(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        limit=limit,
    )


@router.get(
    "/publications/{publication_id}/metrics",
    response_model=list[PerformanceSnapshotOut],
    summary="发布记录的表现快照",
    description="按 1H → 6H → 24H → 7D → 30D 的顺序返回，同一时间桶只有一条。",
)
async def list_metrics(
    workspace_id: UUID,
    publication_id: UUID,
    session: WorkspaceDb,
) -> list[PerformanceSnapshotOut]:
    return await publication_service.list_metrics(
        session,
        workspace_id=workspace_id,
        publication_id=publication_id,
    )


__all__ = ["router"]

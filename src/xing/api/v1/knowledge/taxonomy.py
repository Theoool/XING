"""标签体系接口。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import ContentWrite, WorkspaceDb
from xing.schemas.taxonomy import TagCreate, TagOut, TagUpdate
from xing.services import taxonomy_service

router = APIRouter(prefix="/workspaces/{workspace_id}/taxonomy", tags=["taxonomy"])


@router.get("/tags", response_model=list[TagOut], summary="标签列表")
async def list_tags(
    workspace_id: UUID,
    session: WorkspaceDb,
    dimension: str | None = None,
    include_archived: Annotated[bool, Query()] = False,
) -> list[TagOut]:
    return await taxonomy_service.list_tags(
        session,
        workspace_id=workspace_id,
        dimension=dimension,
        include_archived=include_archived,
    )


@router.post("/tags", response_model=TagOut, status_code=201, summary="创建标签")
async def create_tag(
    workspace_id: UUID,
    payload: TagCreate,
    session: WorkspaceDb,
    _: ContentWrite,
) -> TagOut:
    return await taxonomy_service.create_tag(
        session, workspace_id=workspace_id, payload=payload
    )


@router.patch("/tags/{tag_id}", response_model=TagOut, summary="更新标签")
async def update_tag(
    workspace_id: UUID,
    tag_id: UUID,
    payload: TagUpdate,
    session: WorkspaceDb,
    _: ContentWrite,
) -> TagOut:
    return await taxonomy_service.update_tag(
        session, workspace_id=workspace_id, tag_id=tag_id, payload=payload
    )


@router.post("/tags/{tag_id}/archive", response_model=TagOut, summary="归档标签")
async def archive_tag(
    workspace_id: UUID,
    tag_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> TagOut:
    return await taxonomy_service.archive_tag(
        session, workspace_id=workspace_id, tag_id=tag_id
    )

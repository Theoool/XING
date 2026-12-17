"""本地图片素材库接口。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from xing.api.deps import ContentWrite, CurrentUserId, WorkspaceDb
from xing.schemas.media import (
    MediaAssetOut,
    MediaUploadCommitOut,
    MediaUploadPresignIn,
    MediaUploadPresignOut,
)
from xing.services import media_service

router = APIRouter(prefix="/workspaces/{workspace_id}/media", tags=["media"])


@router.get("", response_model=list[MediaAssetOut], summary="素材库列表 / 搜索")
async def list_media(
    workspace_id: UUID,
    session: WorkspaceDb,
    query: str | None = None,
    source_type: str | None = None,
    license_type: str | None = None,
    tags: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[MediaAssetOut]:
    tag_list = [item.strip() for item in tags.split(",") if item.strip()] if tags else None
    return await media_service.list_assets(
        session,
        workspace_id=workspace_id,
        query=query,
        source_type=source_type,
        license_type=license_type,
        tags=tag_list,
        limit=limit,
    )


@router.get("/{asset_id}", response_model=MediaAssetOut, summary="素材详情")
async def get_media(
    workspace_id: UUID, asset_id: UUID, session: WorkspaceDb
) -> MediaAssetOut:
    return await media_service.get_asset(
        session, workspace_id=workspace_id, asset_id=asset_id
    )


@router.post(
    "/upload/presign",
    response_model=MediaUploadPresignOut,
    summary="申请图片上传地址",
)
async def presign_upload(
    workspace_id: UUID,
    payload: MediaUploadPresignIn,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> MediaUploadPresignOut:
    media_id, storage_key, url, ttl = await media_service.presign_upload(
        workspace_id=workspace_id,
        filename=payload.filename,
        content_type=payload.content_type,
        size_bytes=payload.size_bytes,
    )
    return MediaUploadPresignOut(
        media_id=media_id, storage_key=storage_key, upload_url=url, expires_in=ttl
    )


@router.post(
    "/upload/{media_id}/commit",
    response_model=MediaUploadCommitOut,
    summary="确认图片上传",
)
async def commit_upload(
    workspace_id: UUID,
    media_id: UUID,
    session: WorkspaceDb,
    user_id: CurrentUserId,
    _: ContentWrite,
) -> MediaUploadCommitOut:
    asset, duplicate = await media_service.commit_upload(
        session, workspace_id=workspace_id, user_id=user_id, media_id=media_id
    )
    await session.commit()
    return MediaUploadCommitOut(asset=asset, duplicate=duplicate)


@router.delete("/{asset_id}", status_code=204, summary="删除素材")
async def delete_media(
    workspace_id: UUID,
    asset_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> None:
    await media_service.soft_delete(
        session, workspace_id=workspace_id, asset_id=asset_id
    )
    await session.commit()

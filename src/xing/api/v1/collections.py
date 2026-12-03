"""集合接口。"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from xing.api.deps import ContentWrite, WorkspaceDb
from xing.schemas.asset import AssetOut
from xing.schemas.taxonomy import CollectionCreate, CollectionOut, CollectionUpdate
from xing.services import asset_service, collection_service

router = APIRouter(prefix="/workspaces/{workspace_id}/collections", tags=["collections"])


@router.get("", response_model=list[CollectionOut], summary="集合列表")
async def list_collections(
    workspace_id: UUID, session: WorkspaceDb, include_archived: bool = False
) -> list[CollectionOut]:
    return await collection_service.list_collections(
        session, workspace_id=workspace_id, include_archived=include_archived
    )


@router.post("", response_model=CollectionOut, status_code=201, summary="创建集合")
async def create_collection(
    workspace_id: UUID,
    payload: CollectionCreate,
    session: WorkspaceDb,
    _: ContentWrite,
) -> CollectionOut:
    return await collection_service.create_collection(
        session, workspace_id=workspace_id, payload=payload
    )


@router.patch("/{collection_id}", response_model=CollectionOut, summary="更新集合")
async def update_collection(
    workspace_id: UUID,
    collection_id: UUID,
    payload: CollectionUpdate,
    session: WorkspaceDb,
    _: ContentWrite,
) -> CollectionOut:
    return await collection_service.update_collection(
        session,
        workspace_id=workspace_id,
        collection_id=collection_id,
        payload=payload,
    )


@router.post("/{collection_id}/archive", response_model=CollectionOut, summary="归档集合")
async def archive_collection(
    workspace_id: UUID,
    collection_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> CollectionOut:
    return await collection_service.archive_collection(
        session, workspace_id=workspace_id, collection_id=collection_id
    )


@router.get("/{collection_id}/assets", response_model=list[AssetOut], summary="集合内资产")
async def list_collection_assets(
    workspace_id: UUID, collection_id: UUID, session: WorkspaceDb
) -> list[AssetOut]:
    return await asset_service.list_assets(
        session, workspace_id=workspace_id, collection_id=collection_id, limit=100
    )

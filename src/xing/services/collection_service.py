"""集合：资产的命名容器。"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content
from xing.models.taxonomy import ContentCollection, ContentCollectionItem
from xing.schemas.taxonomy import CollectionCreate, CollectionOut, CollectionUpdate
from xing.services import acl_service


def _out(row: ContentCollection) -> CollectionOut:
    return CollectionOut.model_validate(row)


async def list_collections(
    session: AsyncSession, *, workspace_id: UUID, include_archived: bool = False
) -> list[CollectionOut]:
    # RLS filters private/shared collections; this service does not widen it.
    stmt = select(ContentCollection).where(
        ContentCollection.workspace_id == workspace_id
    )
    if not include_archived:
        stmt = stmt.where(ContentCollection.status == "ACTIVE")
    stmt = stmt.order_by(ContentCollection.updated_at.desc())
    rows = (await session.execute(stmt)).scalars().all()
    return [_out(row) for row in rows]


async def create_collection(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: CollectionCreate,
) -> CollectionOut:
    row = ContentCollection(
        workspace_id=workspace_id,
        name=payload.name.strip(),
        description=payload.description,
        kind=payload.kind,
        status="ACTIVE",
        visibility=payload.visibility,
        created_by=user_id,
    )
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "COLLECTION_EXISTS", "集合名称已存在") from exc
    await session.refresh(row)
    return _out(row)


async def update_collection(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    collection_id: UUID,
    payload: CollectionUpdate,
) -> CollectionOut:
    row = await session.scalar(
        select(ContentCollection).where(
            ContentCollection.id == collection_id,
            ContentCollection.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "COLLECTION_NOT_FOUND", "集合不存在")
    acl_service.require(
        await acl_service.can_manage_collection(session, collection_id),
        action="修改",
        resource="集合",
    )
    changed = payload.model_dump(exclude_unset=True)
    if "visibility" in changed and changed["visibility"] == "SHARED":
        raise ApiError(
            422,
            "USE_PERMISSIONS_ENDPOINT",
            "改为 SHARED 时请通过集合权限接口同时提交授权",
        )
    try:
        async with session.begin_nested():
            for field, value in changed.items():
                setattr(row, field, value.strip() if isinstance(value, str) else value)
            await session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "COLLECTION_EXISTS", "集合名称已存在") from exc
    await session.refresh(row)
    return _out(row)


async def archive_collection(
    session: AsyncSession, *, workspace_id: UUID, collection_id: UUID
) -> CollectionOut:
    row = await session.scalar(
        select(ContentCollection).where(
            ContentCollection.id == collection_id,
            ContentCollection.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "COLLECTION_NOT_FOUND", "集合不存在")
    acl_service.require(
        await acl_service.can_manage_collection(session, collection_id),
        action="归档",
        resource="集合",
    )
    row.status = "ARCHIVED"
    await session.flush()
    await session.refresh(row)
    return _out(row)


async def add_asset(
    session: AsyncSession, *, workspace_id: UUID, collection_id: UUID, content_id: UUID
) -> None:
    collection = await session.scalar(
        select(ContentCollection.id).where(
            ContentCollection.id == collection_id,
            ContentCollection.workspace_id == workspace_id,
        )
    )
    if collection is None:
        raise ApiError(404, "COLLECTION_NOT_FOUND", "集合不存在")
    content = await session.scalar(
        select(Content.id).where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    if not (
        await acl_service.can_manage_collection(session, collection_id)
        or await acl_service.can_write_content(session, content_id)
    ):
        raise ApiError(403, "RESOURCE_FORBIDDEN", "没有权限把资产加入这个集合")
    await session.execute(
        pg_insert(ContentCollectionItem)
        .values(
            workspace_id=workspace_id,
            collection_id=collection_id,
            content_id=content_id,
        )
        .on_conflict_do_nothing(index_elements=["collection_id", "content_id"])
    )
    await session.flush()


async def remove_asset(
    session: AsyncSession, *, workspace_id: UUID, collection_id: UUID, content_id: UUID
) -> None:
    if not (
        await acl_service.can_manage_collection(session, collection_id)
        or await acl_service.can_write_content(session, content_id)
    ):
        raise ApiError(403, "RESOURCE_FORBIDDEN", "没有权限从集合移除资产")
    await session.execute(
        delete(ContentCollectionItem).where(
            ContentCollectionItem.workspace_id == workspace_id,
            ContentCollectionItem.collection_id == collection_id,
            ContentCollectionItem.content_id == content_id,
        )
    )
    await session.flush()


__all__ = [
    "add_asset",
    "remove_asset",
    "archive_collection",
    "create_collection",
    "list_collections",
    "update_collection",
]


async def delete_collection(
    session: AsyncSession, *, workspace_id: UUID, collection_id: UUID
) -> None:
    """删掉一个集合。

    ``contents.collection_id`` 是 SET NULL，所以集合里的资产会留下来、
    只是不再属于任何集合。这比「删集合连带删资产」正确：集合是整理方式，
    不是所有权，用户删一个分组时并不想丢掉里面的内容。
    """
    row = await session.scalar(
        select(ContentCollection).where(
            ContentCollection.id == collection_id,
            ContentCollection.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "COLLECTION_NOT_FOUND", "集合不存在")
    acl_service.require(
        await acl_service.can_manage_collection(session, collection_id),
        action="删除",
        resource="集合",
    )
    await session.delete(row)
    await session.flush()

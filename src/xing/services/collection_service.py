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


def _out(row: ContentCollection) -> CollectionOut:
    return CollectionOut.model_validate(row)


async def list_collections(
    session: AsyncSession, *, workspace_id: UUID, include_archived: bool = False
) -> list[CollectionOut]:
    stmt = select(ContentCollection).where(
        ContentCollection.workspace_id == workspace_id
    )
    if not include_archived:
        stmt = stmt.where(ContentCollection.status == "ACTIVE")
    stmt = stmt.order_by(ContentCollection.updated_at.desc())
    rows = (await session.execute(stmt)).scalars().all()
    return [_out(row) for row in rows]


async def create_collection(
    session: AsyncSession, *, workspace_id: UUID, payload: CollectionCreate
) -> CollectionOut:
    row = ContentCollection(
        workspace_id=workspace_id,
        name=payload.name.strip(),
        description=payload.description,
        kind=payload.kind,
        status="ACTIVE",
    )
    session.add(row)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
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
    changed = payload.model_dump(exclude_unset=True)
    for field, value in changed.items():
        setattr(row, field, value.strip() if isinstance(value, str) else value)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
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
    row.status = "ARCHIVED"
    await session.commit()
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
    await session.execute(
        pg_insert(ContentCollectionItem)
        .values(
            workspace_id=workspace_id,
            collection_id=collection_id,
            content_id=content_id,
        )
        .on_conflict_do_nothing(
            index_elements=["collection_id", "content_id"],
        )
    )
    await session.commit()


async def remove_asset(
    session: AsyncSession, *, workspace_id: UUID, collection_id: UUID, content_id: UUID
) -> None:
    await session.execute(
        delete(ContentCollectionItem).where(
            ContentCollectionItem.workspace_id == workspace_id,
            ContentCollectionItem.collection_id == collection_id,
            ContentCollectionItem.content_id == content_id,
        )
    )
    await session.commit()


__all__ = [
    "add_asset",
    "remove_asset",
    "archive_collection",
    "create_collection",
    "list_collections",
    "update_collection",
]

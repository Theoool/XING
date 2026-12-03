"""集合：资产的命名容器。"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.taxonomy import ContentCollection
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


__all__ = [
    "archive_collection",
    "create_collection",
    "list_collections",
    "update_collection",
]

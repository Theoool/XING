"""标签体系与资产标签关系。"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content
from xing.models.taxonomy import ContentAssetTag, ContentTag
from xing.schemas.taxonomy import AssetTagOut, TagCreate, TagOut, TagUpdate
from xing.services import acl_service


def _tag_out(tag: ContentTag) -> TagOut:
    return TagOut.model_validate(tag)


async def list_tags(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    dimension: str | None = None,
    include_archived: bool = False,
) -> list[TagOut]:
    stmt = select(ContentTag).where(ContentTag.workspace_id == workspace_id)
    if dimension:
        stmt = stmt.where(ContentTag.dimension == dimension)
    if not include_archived:
        stmt = stmt.where(ContentTag.status == "ACTIVE")
    stmt = stmt.order_by(ContentTag.dimension.asc(), ContentTag.name.asc())
    rows = (await session.execute(stmt)).scalars().all()
    return [_tag_out(row) for row in rows]


async def create_tag(
    session: AsyncSession, *, workspace_id: UUID, payload: TagCreate
) -> TagOut:
    if payload.parent_id is not None:
        parent = await session.scalar(
            select(ContentTag.id).where(
                ContentTag.id == payload.parent_id,
                ContentTag.workspace_id == workspace_id,
            )
        )
        if parent is None:
            raise ApiError(404, "PARENT_TAG_NOT_FOUND", "父标签不存在")

    tag = ContentTag(
        workspace_id=workspace_id,
        dimension=payload.dimension,
        name=payload.name.strip(),
        description=payload.description,
        parent_id=payload.parent_id,
        status="ACTIVE",
    )
    try:
        async with session.begin_nested():
            session.add(tag)
            await session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "TAG_EXISTS", "同一维度下已存在同名标签") from exc
    await session.refresh(tag)
    return _tag_out(tag)


async def update_tag(
    session: AsyncSession, *, workspace_id: UUID, tag_id: UUID, payload: TagUpdate
) -> TagOut:
    tag = await session.scalar(
        select(ContentTag).where(
            ContentTag.id == tag_id, ContentTag.workspace_id == workspace_id
        )
    )
    if tag is None:
        raise ApiError(404, "TAG_NOT_FOUND", "标签不存在")
    changed = payload.model_dump(exclude_unset=True)
    for field, value in changed.items():
        setattr(tag, field, value.strip() if isinstance(value, str) else value)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "TAG_EXISTS", "同一维度下已存在同名标签") from exc
    await session.refresh(tag)
    return _tag_out(tag)


async def archive_tag(session: AsyncSession, *, workspace_id: UUID, tag_id: UUID) -> TagOut:
    tag = await session.scalar(
        select(ContentTag).where(
            ContentTag.id == tag_id, ContentTag.workspace_id == workspace_id
        )
    )
    if tag is None:
        raise ApiError(404, "TAG_NOT_FOUND", "标签不存在")
    tag.status = "ARCHIVED"
    await session.flush()
    await session.refresh(tag)
    return _tag_out(tag)


async def list_asset_tags(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> list[AssetTagOut]:
    exists = await session.scalar(
        select(Content.id).where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    if exists is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")

    rows = (
        await session.execute(
            select(ContentTag, ContentAssetTag.confidence, ContentAssetTag.source)
            .join(ContentAssetTag, ContentAssetTag.tag_id == ContentTag.id)
            .where(
                ContentAssetTag.workspace_id == workspace_id,
                ContentAssetTag.content_id == content_id,
            )
            .order_by(ContentTag.dimension.asc(), ContentTag.name.asc())
        )
    ).all()
    return [
        AssetTagOut(
            id=tag.id,
            dimension=tag.dimension,
            name=tag.name,
            description=tag.description,
            confidence=float(confidence),
            source=source,
        )
        for tag, confidence, source in rows
    ]


async def set_asset_tags(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    tag_ids: list[UUID],
) -> list[AssetTagOut]:
    exists = await session.scalar(
        select(Content.id).where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    if exists is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    acl_service.require(
        await acl_service.can_write_content(session, content_id),
        action="修改",
        resource="资产",
    )
    if len(set(tag_ids)) > 8:
        raise ApiError(422, "TOO_MANY_TAGS", "单资产最多 8 个标签")

    unique_ids = list(dict.fromkeys(tag_ids))
    if unique_ids:
        valid = (
            (
                await session.execute(
                    select(ContentTag.id).where(
                        ContentTag.workspace_id == workspace_id,
                        ContentTag.id.in_(unique_ids),
                        ContentTag.status == "ACTIVE",
                    )
                )
            )
            .scalars()
            .all()
        )
        if len(valid) != len(unique_ids):
            raise ApiError(422, "TAG_INVALID", "包含不存在或已归档的标签")

    await session.execute(
        delete(ContentAssetTag).where(
            ContentAssetTag.workspace_id == workspace_id,
            ContentAssetTag.content_id == content_id,
        )
    )
    session.add_all(
        [
            ContentAssetTag(
                workspace_id=workspace_id,
                content_id=content_id,
                tag_id=tag_id,
                confidence=1,
                source="HUMAN",
            )
            for tag_id in unique_ids
        ]
    )
    await session.flush()
    return await list_asset_tags(
        session, workspace_id=workspace_id, content_id=content_id
    )


__all__ = [
    "archive_tag",
    "create_tag",
    "list_asset_tags",
    "list_tags",
    "set_asset_tags",
    "update_tag",
]

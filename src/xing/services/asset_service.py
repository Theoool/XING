"""内容资产服务。

资产复用 ``contents`` 表；正文修改仍然走版本表。
这里不碰 approvals：READY 是署名，不是审批链。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID

import structlog
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from xing.core.errors import ApiError
from xing.models.asset import AssetEvent
from xing.models.content import Content, ContentStatus, ContentVersion
from xing.models.taxonomy import (
    ContentAssetTag,
    ContentCollection,
    ContentCollectionItem,
    ContentTag,
)
from xing.schemas.asset import (
    AssetBriefUpdate,
    AssetCreate,
    AssetOut,
    AssetUpdate,
    AssetVariantCreate,
    FactCheckOut,
)
from xing.schemas.content import ContentVersionOut
from xing.services import acl_service, voice_service

log = structlog.get_logger(__name__)


def _content_type_for(asset_type: str) -> str:
    return {
        "SCRIPT": "VIDEO_SCRIPT",
        "AUDIO": "AUDIO",
        "POST": "POST",
    }.get(asset_type, "ARTICLE")


def _to_out(content: Content) -> AssetOut:
    return AssetOut.model_validate(content)


def _to_summary(content: Content) -> AssetOut:
    return AssetOut(
        id=content.id,
        topic_id=content.topic_id,
        decision_id=content.decision_id,
        title=content.title,
        asset_type=content.asset_type,
        asset_kind=content.asset_kind,
        summary=content.summary,
        content_type=content.content_type,
        status=content.status,
        visibility=content.visibility,
        language=content.language,
        source_type=content.source_type,
        source_ref=content.source_ref,
        parent_asset_id=content.parent_asset_id,
        variant_group_id=content.variant_group_id,
        detached_at=content.detached_at,
        collection_id=content.collection_id,
        ready_at=content.ready_at,
        ready_by=content.ready_by,
        current_version_number=content.current_version_number,
        lock_version=content.lock_version,
        created_at=content.created_at,
        updated_at=content.updated_at,
        current_version=None,
    )


def _event(
    *,
    workspace_id: UUID,
    content_id: UUID,
    event_type: str,
    actor_id: UUID | None,
    payload: dict[str, object] | None = None,
) -> AssetEvent:
    return AssetEvent(
        workspace_id=workspace_id,
        content_id=content_id,
        event_type=event_type,
        actor_id=actor_id,
        payload=payload or {},
    )


async def _assert_parent(session: AsyncSession, workspace_id: UUID, parent_id: UUID) -> None:
    exists = (
        await session.execute(
            select(Content.id).where(
                Content.id == parent_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        raise ApiError(404, "PARENT_ASSET_NOT_FOUND", "父资产不存在")


async def _assert_collection(
    session: AsyncSession, workspace_id: UUID, collection_id: UUID
) -> None:
    exists = (
        await session.execute(
            select(ContentCollection.id).where(
                ContentCollection.id == collection_id,
                ContentCollection.workspace_id == workspace_id,
                ContentCollection.status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        raise ApiError(404, "COLLECTION_NOT_FOUND", "集合不存在或已归档")


async def create_asset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: AssetCreate,
) -> AssetOut:
    if payload.parent_asset_id is not None:
        await _assert_parent(session, workspace_id, payload.parent_asset_id)
    if payload.collection_id is not None:
        await _assert_collection(session, workspace_id, payload.collection_id)

    content = Content(
        workspace_id=workspace_id,
        title=payload.title,
        asset_type=payload.asset_type,
        asset_kind=payload.asset_kind,
        summary=payload.summary,
        content_type=_content_type_for(payload.asset_type),
        status=ContentStatus.DRAFT,
        visibility=payload.visibility,
        language=payload.language,
        source_type=payload.source_type,
        source_ref=payload.source_ref,
        parent_asset_id=payload.parent_asset_id,
        collection_id=payload.collection_id,
        current_version_number=1,
        lock_version=0,
        created_by=user_id,
    )
    session.add(content)
    await session.flush()

    if payload.body:
        session.add(
            ContentVersion(
                workspace_id=workspace_id,
                content_id=content.id,
                version_number=1,
                title=payload.title,
                body=payload.body,
                change_summary="initial",
                created_by=user_id,
            )
        )

    session.add(
        _event(
            workspace_id=workspace_id,
            content_id=content.id,
            event_type="CREATED",
            actor_id=user_id,
            payload={"asset_type": payload.asset_type, "asset_kind": payload.asset_kind},
        )
    )
    await session.commit()
    if payload.body:
        from xing.services import reindex_service

        await reindex_service.enqueue_reindex(
            session,
            workspace_id=workspace_id,
            content_id=content.id,
            version=1,
            check_acl=False,
        )
    return await get_asset(session, workspace_id=workspace_id, content_id=content.id)


async def get_asset(session: AsyncSession, *, workspace_id: UUID, content_id: UUID) -> AssetOut:
    content = (
        await session.execute(
            select(Content)
            .where(
                Content.id == content_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    return _to_out(content)


async def list_assets(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    asset_type: str | None = None,
    asset_kind: str | None = None,
    status: str | None = None,
    collection_id: UUID | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[AssetOut]:
    stmt = select(Content).where(
        Content.workspace_id == workspace_id,
        Content.deleted_at.is_(None),
    )
    if asset_type:
        stmt = stmt.where(Content.asset_type == asset_type)
    if asset_kind:
        stmt = stmt.where(Content.asset_kind == asset_kind)
    if status:
        stmt = stmt.where(Content.status == status)
    if collection_id:
        member_ids = select(ContentCollectionItem.content_id).where(
            ContentCollectionItem.workspace_id == workspace_id,
            ContentCollectionItem.collection_id == collection_id,
        )
        stmt = stmt.where(
            or_(Content.collection_id == collection_id, Content.id.in_(member_ids))
        )
    if q:
        needle = f"%{q.strip()}%"
        tag_match = exists(
            select(1)
            .select_from(ContentAssetTag)
            .join(ContentTag, ContentTag.id == ContentAssetTag.tag_id)
            .where(
                ContentAssetTag.content_id == Content.id,
                ContentAssetTag.workspace_id == workspace_id,
                ContentTag.name.ilike(needle),
            )
        )
        stmt = stmt.where(
            or_(
                Content.title.ilike(needle),
                Content.summary.ilike(needle),
                tag_match,
            )
        )
    stmt = (
        stmt.order_by(Content.updated_at.desc(), Content.id.desc())
        .offset(max(0, offset))
        .limit(limit)
    )

    rows = (await session.execute(stmt)).scalars().all()
    return [_to_summary(row) for row in rows]


async def _lock_asset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    allow_archived: bool = False,
) -> Content:
    content = (
        await session.execute(
            select(Content)
            .options(lazyload(Content.current_version))
            .where(
                Content.id == content_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    if content.status == ContentStatus.ARCHIVED and not allow_archived:
        raise ApiError(409, "ASSET_ARCHIVED", "已归档的资产不能修改")
    return content


async def update_asset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    payload: AssetUpdate,
) -> AssetOut:
    content = await _lock_asset(session, workspace_id=workspace_id, content_id=content_id)
    acl_service.require(
        await acl_service.can_write_content(session, content_id),
        action="修改",
        resource="资产",
    )
    changed = payload.model_dump(exclude_unset=True)
    if not changed:
        return await get_asset(session, workspace_id=workspace_id, content_id=content_id)
    if "visibility" in changed:
        acl_service.require(
            await acl_service.can_manage_content(session, content_id),
            action="修改可见性",
            resource="资产",
        )

    for field in (
        "title",
        "summary",
        "asset_type",
        "asset_kind",
        "source_type",
        "source_ref",
        "collection_id",
        "visibility",
        "language",
    ):
        if field in changed:
            setattr(content, field, changed[field])
    if "collection_id" in changed and content.collection_id is not None:
        await _assert_collection(session, workspace_id, content.collection_id)
    if "asset_type" in changed:
        content.content_type = _content_type_for(content.asset_type)
    content.lock_version = Content.lock_version + 1
    session.add(
        _event(
            workspace_id=workspace_id,
            content_id=content_id,
            event_type="UPDATED",
            actor_id=user_id,
            payload={"fields": sorted(changed)},
        )
    )
    await session.commit()
    return await get_asset(session, workspace_id=workspace_id, content_id=content_id)


async def add_version(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    body: str,
    title: str | None = None,
    change_summary: str | None = None,
    extra_metadata: dict[str, object] | None = None,
) -> AssetOut:
    content = await _lock_asset(session, workspace_id=workspace_id, content_id=content_id)
    acl_service.require(
        await acl_service.can_write_content(session, content_id),
        action="修改",
        resource="资产",
    )
    next_number = content.current_version_number + 1
    next_title = title or content.title
    session.add(
        ContentVersion(
            workspace_id=workspace_id,
            content_id=content_id,
            version_number=next_number,
            title=next_title,
            body=body,
            extra_metadata=dict(extra_metadata or {}),
            change_summary=change_summary,
            created_by=user_id,
        )
    )
    content.current_version_number = next_number
    content.title = next_title
    content.lock_version = Content.lock_version + 1
    if content.status == ContentStatus.READY:
        content.status = ContentStatus.DRAFT
        content.ready_at = None
        content.ready_by = None
    session.add(
        _event(
            workspace_id=workspace_id,
            content_id=content_id,
            event_type="VERSION_ADDED",
            actor_id=user_id,
            payload={"version": next_number, "change_summary": change_summary},
        )
    )
    await session.commit()
    await voice_service.enqueue_capture(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        created_by=user_id,
        previous=next_number - 1,
        current=next_number,
        machine_authored=bool((extra_metadata or {}).get("agent")),
    )
    from xing.services import reindex_service

    await reindex_service.enqueue_reindex(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        version=next_number,
        check_acl=False,
    )
    return await get_asset(session, workspace_id=workspace_id, content_id=content_id)


async def get_fact_check(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> FactCheckOut:
    content = await session.scalar(
        select(Content).where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    version = await session.scalar(
        select(ContentVersion)
        .where(
            ContentVersion.content_id == content_id,
            ContentVersion.workspace_id == workspace_id,
        )
        .order_by(ContentVersion.version_number.desc())
        .limit(1)
    )
    if version is None:
        raise ApiError(404, "ASSET_VERSION_NOT_FOUND", "资产还没有正文版本")
    return FactCheckOut(
        asset_id=content.id,
        version=version.version_number,
        fact_check=(version.extra_metadata or {}).get("fact_check"),
    )


async def update_brief(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    payload: AssetBriefUpdate,
) -> AssetOut:
    content = await session.scalar(
        select(Content)
        .where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    acl_service.require(
        await acl_service.can_write_content(session, content_id),
        action="修改",
        resource="资产",
    )
    latest = await session.scalar(
        select(ContentVersion)
        .where(
            ContentVersion.content_id == content_id,
            ContentVersion.workspace_id == workspace_id,
        )
        .order_by(ContentVersion.version_number.desc())
        .limit(1)
    )
    if latest is None or latest.extra_metadata.get("brief") is None:
        raise ApiError(409, "NOT_A_BRIEF", "这不是一份可编辑的 Brief 资产")
    metadata = dict(latest.extra_metadata or {})
    metadata["brief"] = payload.brief.model_dump(mode="json")
    next_version = latest.version_number + 1
    content.title = payload.brief.working_title[:300]
    content.summary = payload.brief.thesis
    content.current_version_number = next_version
    content.lock_version += 1
    content.updated_at = datetime.now(UTC)
    session.add(
        ContentVersion(
            workspace_id=workspace_id,
            content_id=content.id,
            version_number=next_version,
            title=content.title,
            body=json.dumps(metadata["brief"], ensure_ascii=False, indent=2),
            change_summary=payload.change_summary,
            extra_metadata=metadata,
            created_by=None,
        )
    )
    await session.commit()
    from xing.services import reindex_service

    await reindex_service.enqueue_reindex(
        session,
        workspace_id=workspace_id,
        content_id=content_id,
        version=next_version,
        check_acl=False,
    )
    return await get_asset(session, workspace_id=workspace_id, content_id=content_id)


async def create_variant(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    payload: AssetVariantCreate,
) -> AssetOut:
    parent = await _lock_asset(session, workspace_id=workspace_id, content_id=content_id)
    acl_service.require(
        await acl_service.can_write_content(session, content_id),
        action="修改",
        resource="资产",
    )
    parent_version = (
        await session.execute(
            select(ContentVersion).where(
                ContentVersion.content_id == content_id,
                ContentVersion.version_number == parent.current_version_number,
            )
        )
    ).scalar_one_or_none()
    if parent_version is None:
        raise ApiError(409, "ASSET_EMPTY", "母资产还没有正文版本，不能生成变体")

    if payload.collection_id is not None:
        await _assert_collection(session, workspace_id, payload.collection_id)

    title = payload.title or f"{parent.title} · {payload.asset_type}"
    child = Content(
        workspace_id=workspace_id,
        title=title,
        asset_type=payload.asset_type,
        asset_kind="DERIVED",
        summary=parent.summary,
        content_type=_content_type_for(payload.asset_type),
        status=ContentStatus.DRAFT,
        visibility=parent.visibility,
        language=parent.language,
        source_type="GENERATED",
        source_ref=f"variant_of:{parent.id}",
        parent_asset_id=parent.id,
        variant_group_id=parent.variant_group_id or parent.id,
        collection_id=payload.collection_id or parent.collection_id,
        current_version_number=1,
        lock_version=0,
        created_by=user_id,
    )
    session.add(child)
    await session.flush()
    session.add(
        ContentVersion(
            workspace_id=workspace_id,
            content_id=child.id,
            version_number=1,
            title=title,
            body=payload.body if payload.body is not None else parent_version.body,
            change_summary="variant",
            extra_metadata={"variant_of": str(parent.id)},
            created_by=user_id,
        )
    )
    session.add(
        _event(
            workspace_id=workspace_id,
            content_id=child.id,
            event_type="VARIANT_CREATED",
            actor_id=user_id,
            payload={"parent_asset_id": str(parent.id), "asset_type": payload.asset_type},
        )
    )
    await session.commit()
    from xing.services import reindex_service

    await reindex_service.enqueue_reindex(
        session,
        workspace_id=workspace_id,
        content_id=child.id,
        version=1,
        check_acl=False,
    )
    return await get_asset(session, workspace_id=workspace_id, content_id=child.id)


async def list_variants(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> list[AssetOut]:
    await get_asset(session, workspace_id=workspace_id, content_id=content_id)
    rows = (
        (
            await session.execute(
                select(Content)
                .where(
                    Content.workspace_id == workspace_id,
                    Content.parent_asset_id == content_id,
                    Content.deleted_at.is_(None),
                )
                .order_by(Content.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [_to_summary(row) for row in rows]


async def mark_ready(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    note: str | None = None,
) -> AssetOut:
    content = await _lock_asset(session, workspace_id=workspace_id, content_id=content_id)
    acl_service.require(
        await acl_service.can_write_content(session, content_id),
        action="修改",
        resource="资产",
    )
    has_version = (
        await session.execute(
            select(ContentVersion.id).where(
                ContentVersion.content_id == content_id,
                ContentVersion.version_number == content.current_version_number,
            )
        )
    ).scalar_one_or_none()
    if has_version is None:
        raise ApiError(409, "ASSET_EMPTY", "资产还没有正文版本，不能标记 READY")
    content.status = ContentStatus.READY
    content.ready_at = func.now()
    content.ready_by = user_id
    content.lock_version = Content.lock_version + 1
    session.add(
        _event(
            workspace_id=workspace_id,
            content_id=content_id,
            event_type="READY",
            actor_id=user_id,
            payload={"note": note, "version": content.current_version_number},
        )
    )
    await session.commit()
    # 定稿的正文才算「他的作品」，这一刻档案里应当多一篇样本。
    try:
        await voice_service.enqueue_rebuild(
            session,
            workspace_id=workspace_id,
            created_by=user_id,
            source="auto",
        )
    except Exception as exc:  # noqa: BLE001 —— 学习是附带的
        log.warning(
            "asset.voice_rebuild_skipped",
            workspace_id=str(workspace_id),
            content_id=str(content_id),
            error=str(exc)[:200],
        )
    return await get_asset(session, workspace_id=workspace_id, content_id=content_id)


async def restore_asset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
) -> AssetOut:
    content = await _lock_asset(
        session, workspace_id=workspace_id, content_id=content_id, allow_archived=True
    )
    if content.status != ContentStatus.ARCHIVED:
        raise ApiError(409, "ASSET_NOT_ARCHIVED", "资产未归档")
    content.status = (
        ContentStatus.READY
        if content.ready_at is not None and content.ready_by is not None
        else ContentStatus.DRAFT
    )
    content.lock_version = Content.lock_version + 1
    session.add(
        _event(
            workspace_id=workspace_id,
            content_id=content_id,
            event_type="RESTORED",
            actor_id=user_id,
            payload={"status": content.status, "version": content.current_version_number},
        )
    )
    await session.commit()
    return await get_asset(session, workspace_id=workspace_id, content_id=content_id)


async def archive_asset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
) -> AssetOut:
    content = await _lock_asset(
        session, workspace_id=workspace_id, content_id=content_id, allow_archived=True
    )
    acl_service.require(
        await acl_service.can_manage_content(session, content_id),
        action="归档",
        resource="资产",
    )
    content.status = ContentStatus.ARCHIVED
    content.lock_version = Content.lock_version + 1
    session.add(
        _event(
            workspace_id=workspace_id,
            content_id=content_id,
            event_type="ARCHIVED",
            actor_id=user_id,
            payload={"version": content.current_version_number},
        )
    )
    await session.commit()
    return await get_asset(session, workspace_id=workspace_id, content_id=content_id)


async def list_versions(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> list[ContentVersionOut]:
    # 先确认资产属于这个工作区，否则空列表会掩盖越权。
    await get_asset(session, workspace_id=workspace_id, content_id=content_id)
    rows = (
        (
            await session.execute(
                select(ContentVersion)
                .where(
                    ContentVersion.content_id == content_id,
                    ContentVersion.workspace_id == workspace_id,
                )
                .order_by(ContentVersion.version_number.desc())
            )
        )
        .scalars()
        .all()
    )
    return [ContentVersionOut.model_validate(row) for row in rows]

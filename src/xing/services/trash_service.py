"""内容回收站：软删除、恢复、30 天清理。

删除不碰正文、版本、标签和引用。回收站只通过 ``deleted_at`` 表达，
状态仍保留删除前的 DRAFT/READY/ARCHIVED —— 恢复时必须原样回来。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from xing.core.errors import ApiError
from xing.models.asset import AssetEvent
from xing.models.content import Content
from xing.schemas.asset import AssetOut, TrashedAssetOut, TrashEmptyOut
from xing.services import acl_service

log = structlog.get_logger(__name__)

TRASH_RETENTION_DAYS = 30


def _expires_at(deleted_at: datetime) -> datetime:
    return deleted_at + timedelta(days=TRASH_RETENTION_DAYS)


def to_trashed_out(content: Content, *, now: datetime | None = None) -> TrashedAssetOut:
    assert content.deleted_at is not None
    now = now or datetime.now(UTC)
    expires_at = _expires_at(content.deleted_at)
    seconds = (expires_at - now).total_seconds()
    days_left = max(0, int((seconds + 86399) // 86400))
    summary = AssetOut(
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
    return TrashedAssetOut(
        **summary.model_dump(),
        deleted_at=content.deleted_at,
        deleted_by=content.deleted_by,
        expires_at=expires_at,
        days_left=days_left,
    )


async def trash_asset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
) -> Content:
    """移入回收站。重复删除是幂等的，不重复写事件。"""
    content = (
        await session.execute(
            select(Content)
            .options(lazyload(Content.current_version))
            .where(Content.id == content_id, Content.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    acl_service.require(
        await acl_service.can_manage_content(session, content_id),
        action="删除",
        resource="资产",
    )
    if content.deleted_at is not None:
        return content

    content.deleted_at = datetime.now(UTC)
    content.deleted_by = user_id
    # 不取消 approvals：CANCELLED 会触发状态触发器把 READY 改成 DRAFT，
    # 而回收站要求恢复时原样回来。待审记录留在历史里，列表侧已经排除
    # deleted_at 非空的资产，不会出现“回收站里还在等人审”的入口。
    session.add(
        AssetEvent(
            workspace_id=workspace_id,
            content_id=content_id,
            event_type="TRASHED",
            actor_id=user_id,
            payload={"status": content.status, "version": content.current_version_number},
        )
    )
    await session.commit()
    await session.refresh(content)
    return content


async def restore_asset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
) -> Content:
    content = (
        await session.execute(
            select(Content)
            .options(lazyload(Content.current_version))
            .where(Content.id == content_id, Content.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    acl_service.require(
        await acl_service.can_manage_content(session, content_id),
        action="恢复",
        resource="资产",
    )
    if content.deleted_at is None:
        raise ApiError(409, "ASSET_NOT_TRASHED", "资产不在回收站")

    content.deleted_at = None
    content.deleted_by = None
    session.add(
        AssetEvent(
            workspace_id=workspace_id,
            content_id=content_id,
            event_type="RESTORED_FROM_TRASH",
            actor_id=user_id,
            payload={"status": content.status, "version": content.current_version_number},
        )
    )
    await session.commit()
    await session.refresh(content)
    return content


async def purge_asset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
) -> None:
    """彻底删除一条已在回收站的资产。

    只允许删 ``deleted_at`` 非空的：删除在线资产必须经过「移入回收站」这一步。
    这不是为了多一次点击，而是让「删错了」还有 30 天的后悔窗口 —— 直接物理
    删除没有第二次机会，任何一次误触都不可逆。

    ``productions.content_id`` 是 RESTRICT，被它引用时数据库会拒绝。捕获后
    转成 409 而不是 500：用户看到的是「这篇已经有视频产物，先删产物」，
    而不是一个堆栈。
    """
    content = (
        await session.execute(
            select(Content)
            .options(lazyload(Content.current_version))
            .where(Content.id == content_id, Content.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if content is None:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    acl_service.require(
        await acl_service.can_manage_content(session, content_id),
        action="彻底删除",
        resource="资产",
    )
    if content.deleted_at is None:
        raise ApiError(
            409, "ASSET_NOT_TRASHED", "只能彻底删除回收站里的资产，请先移入回收站"
        )

    try:
        await session.execute(
            delete(Content).where(
                Content.id == content_id,
                Content.workspace_id == workspace_id,
            )
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ApiError(
            409, "ASSET_IN_USE", "这篇资产还有下游产物引用，先删除产物再彻底删除"
        ) from exc


async def _delete_each(
    session: AsyncSession, *, ids: list[UUID], workspace_id: UUID | None
) -> tuple[list[UUID], list[UUID]]:
    """逐条物理删除；被下游产物 RESTRICT 引用的跳过而不是拖垮整批。

    每条删除放在 savepoint 里：IntegrityError 只回滚当前这一条，外层事务和
    同一批里的其它资产仍可继续。返回 ``(purged_ids, skipped_ids)``。
    """
    purged: list[UUID] = []
    skipped: list[UUID] = []
    for content_id in ids:
        stmt = delete(Content).where(Content.id == content_id)
        if workspace_id is not None:
            stmt = stmt.where(Content.workspace_id == workspace_id)
        try:
            async with session.begin_nested():
                result = await session.execute(stmt)
                if getattr(result, "rowcount", 0):
                    purged.append(content_id)
        except IntegrityError:
            skipped.append(content_id)
    await session.commit()
    return purged, skipped


async def empty_trash(session: AsyncSession, *, workspace_id: UUID) -> TrashEmptyOut:
    """清空当前工作区的回收站。

    不做「全库清空」：``workspace_id`` 必填，避免一个漏参数就清掉别人的库。
    被下游产物引用的资产会放进 ``in_use_ids``，让前端能提示用户先删产物。
    """
    ids = list(
        (
            await session.execute(
                select(Content.id).where(
                    Content.workspace_id == workspace_id,
                    Content.deleted_at.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    purged, skipped = await _delete_each(session, ids=ids, workspace_id=workspace_id)
    if skipped:
        log.info(
            "trash.empty_skipped_in_use",
            workspace_id=str(workspace_id),
            skipped=len(skipped),
        )
    return TrashEmptyOut(purged=len(purged), skipped=len(skipped), in_use_ids=skipped)


async def list_trash(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 50
) -> list[TrashedAssetOut]:
    # 顺手清理过期项，但只能动当前工作区：否则一次打开回收站会跨租户删数据，
    # 还可能因为别的工作区有引用冲突让本次列表请求失败。
    await purge_expired(session, workspace_id=workspace_id)
    now = datetime.now(UTC)
    rows = (
        (
            await session.execute(
                select(Content)
                .where(
                    Content.workspace_id == workspace_id,
                    Content.deleted_at.is_not(None),
                )
                .order_by(Content.deleted_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [to_trashed_out(row, now=now) for row in rows]


async def purge_expired(
    session: AsyncSession, *, now: datetime | None = None, workspace_id: UUID | None = None
) -> int:
    """物理删除超过 30 天的回收站资产。返回删除行数。

    由 worker 维护循环每小时调用；``list_trash`` 也顺手调用一次，
    这样即使维护进程没跑，用户打开回收站时过期项也不会继续显示。
    """
    cutoff = (now or datetime.now(UTC)) - timedelta(days=TRASH_RETENTION_DAYS)
    conditions = [Content.deleted_at.is_not(None), Content.deleted_at < cutoff]
    if workspace_id is not None:
        conditions.append(Content.workspace_id == workspace_id)
    ids = list(
        (await session.execute(select(Content.id).where(*conditions))).scalars().all()
    )
    purged, skipped = await _delete_each(session, ids=ids, workspace_id=workspace_id)
    if skipped:
        log.info(
            "trash.expired_skipped_in_use",
            workspace_id=str(workspace_id) if workspace_id else None,
            skipped=len(skipped),
        )
    return len(purged)


__all__ = [
    "TRASH_RETENTION_DAYS",
    "empty_trash",
    "list_trash",
    "purge_asset",
    "purge_expired",
    "restore_asset",
    "to_trashed_out",
    "trash_asset",
]

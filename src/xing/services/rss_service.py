"""RSS 源管理、采集运行观测与事件落库。

服务层分三类调用者：

- API 用绑定 RLS 的 ``WorkspaceDb`` 做 CRUD / 统计；
- worker 用 ``WorkerSession``（BYPASSRLS）执行采集，但每个函数仍显式带
  ``workspace_id``，不依赖连接角色替它守租户边界；
- 调度器用 ``WorkerSession`` 扫描到期源并入队任务。

采集结果不新建新闻表，直接 upsert 到 ``external_events``。这样热点排序、
事件搜索、``(workspace_id, source_type, external_id)`` 幂等键都只有一份实现。
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, literal_column, or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.authz import Perm, has_permission
from xing.core.config import settings
from xing.core.errors import ApiError
from xing.core.pagination import decode_cursor, encode_cursor
from xing.models.asset import ContentChunk
from xing.models.content import Content
from xing.models.core import Workspace, WorkspaceMember
from xing.models.event import ExternalEvent
from xing.models.rss import RssFetchRun, RssSource
from xing.models.task import Task, TaskStatus
from xing.rss.parser import FeedItem
from xing.schemas.asset import AssetImport, AssetImportOut, AssetUrlImport
from xing.schemas.rss import (
    RssCollectDueOut,
    RssRunOut,
    RssRunStatus,
    RssSourceCreate,
    RssSourceOut,
    RssSourceUpdate,
    RssStatsOut,
    RssTriggerType,
)
from xing.schemas.task import TaskCreate, TaskOut
from xing.search.sources import classify
from xing.services import asset_service, event_embedding, task_service

COLLECT_TASK_TYPE = "collect_rss"
_ACTIVE_TASK_STATUSES = (
    TaskStatus.PENDING,
    TaskStatus.READY,
    TaskStatus.RUNNING,
    TaskStatus.RETRYING,
)


def _now() -> datetime:
    return datetime.now(UTC)


async def _active_memberships(
    session: AsyncSession, *, user_id: UUID
) -> list[tuple[UUID, str]]:
    """当前用户仍在参与中的工作区及角色。

    workspaces / workspace_members 没有 RLS，所以查询显式带 user_id，
    与 workspace_service 的规则一致。
    """
    rows = (
        await session.execute(
            select(Workspace.id, WorkspaceMember.role)
            .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
            .where(
                WorkspaceMember.user_id == user_id,
                Workspace.status == "ACTIVE",
            )
        )
    ).all()
    return [(workspace_id, role) for workspace_id, role in rows]


async def _active_member_workspace_ids(session: AsyncSession, *, user_id: UUID) -> list[UUID]:
    return [workspace_id for workspace_id, _ in await _active_memberships(session, user_id=user_id)]


async def _editable_workspace_ids(session: AsyncSession, *, user_id: UUID) -> set[UUID]:
    return {
        workspace_id
        for workspace_id, role in await _active_memberships(session, user_id=user_id)
        if has_permission(role, Perm.EVENT_WRITE)
    }


def _clone_values(
    source: RssSource,
    *,
    workspace_id: UUID,
    user_id: UUID,
    now: datetime,
) -> dict[str, Any]:
    """生成同一订阅组在新工作区的副本。

    只复制订阅配置，不复制 ETag / Last-Modified / 失败计数等采集状态：
    副本第一次抓取必须拿到完整 feed，否则复用原工作区的 ETag 可能直接 304，
    新工作区就永远没有内容。
    """
    return {
        "workspace_id": workspace_id,
        "share_group_id": source.share_group_id,
        "name": source.name,
        "url": source.url,
        "site_url": source.site_url,
        "feed_title": source.feed_title,
        "category": source.category,
        "source_platform": source.source_platform,
        "feed_kind": source.feed_kind,
        "status": source.status,
        "fetch_interval_minutes": source.fetch_interval_minutes,
        "include_keywords": list(source.include_keywords or []),
        "exclude_keywords": list(source.exclude_keywords or []),
        "next_run_at": now
        if source.status == "ACTIVE"
        else now + timedelta(minutes=source.fetch_interval_minutes),
        "created_by": user_id,
    }


def _copy_shared_fields(
    target: RssSource,
    source: RssSource,
    *,
    fields: set[str],
    now: datetime,
    url_changed: bool,
) -> None:
    """把订阅配置同步到同组副本，保留副本自己的采集状态。"""
    target.name = source.name
    target.url = source.url
    target.site_url = source.site_url
    target.category = source.category
    target.source_platform = source.source_platform
    target.feed_kind = source.feed_kind
    target.fetch_interval_minutes = source.fetch_interval_minutes
    target.include_keywords = list(source.include_keywords or [])
    target.exclude_keywords = list(source.exclude_keywords or [])

    if url_changed:
        target.feed_title = None
        target.etag = None
        target.last_modified = None
        target.consecutive_failures = 0
        target.auto_paused = False
        target.last_error = None
        if target.status == "ACTIVE":
            target.next_run_at = now

    # status 不跟着自动暂停的运行时状态走，只同步用户显式提交的状态切换。
    if "status" in fields:
        target.status = source.status
        if source.status == "ACTIVE":
            target.auto_paused = False
            target.consecutive_failures = 0
            target.last_error = None
            target.next_run_at = now
        else:
            target.auto_paused = False
            target.next_run_at = now + timedelta(minutes=target.fetch_interval_minutes)


async def get_source(session: AsyncSession, *, workspace_id: UUID, source_id: UUID) -> RssSource:
    source = (
        await session.execute(
            select(RssSource).where(
                RssSource.id == source_id, RssSource.workspace_id == workspace_id
            )
        )
    ).scalar_one_or_none()
    if source is None:
        raise ApiError(404, "RSS_SOURCE_NOT_FOUND", "RSS 源不存在")
    return source


async def list_sources(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID | None = None,
    status: str | None = None,
    query: str | None = None,
    limit: int = 100,
) -> list[RssSourceOut]:
    # 老数据没有副本，新建的工作区也还没有副本；进入列表时幂等补齐。
    if user_id is not None:
        await sync_user_sources_to_workspace(
            session, workspace_id=workspace_id, user_id=user_id
        )
    stmt = select(RssSource).where(RssSource.workspace_id == workspace_id)
    if status:
        stmt = stmt.where(RssSource.status == status)
    if query:
        pattern = f"%{query}%"
        stmt = stmt.where(
            RssSource.name.ilike(pattern)
            | RssSource.url.ilike(pattern)
            | func.coalesce(RssSource.category, "").ilike(pattern)
        )
    stmt = stmt.order_by(RssSource.created_at.desc()).limit(limit)
    sources = (await session.execute(stmt)).scalars().all()
    return [RssSourceOut.model_validate(source, from_attributes=True) for source in sources]


async def create_source(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: RssSourceCreate,
) -> RssSourceOut:
    now = _now()
    source_id = uuid4()
    source = RssSource(
        id=source_id,
        workspace_id=workspace_id,
        # 第一行和后续副本共用一个组 ID；显式赋值，避免依赖数据库默认。
        share_group_id=source_id,
        name=payload.name.strip(),
        url=payload.url,
        site_url=payload.site_url,
        category=payload.category.strip() if payload.category else None,
        source_platform=payload.source_platform.strip().upper(),
        feed_kind=payload.feed_kind,
        status=payload.status,
        fetch_interval_minutes=payload.fetch_interval_minutes,
        include_keywords=payload.include_keywords,
        exclude_keywords=payload.exclude_keywords,
        next_run_at=now
        if payload.status == "ACTIVE"
        else now + timedelta(minutes=payload.fetch_interval_minutes),
        created_by=user_id,
    )
    session.add(source)
    try:
        await session.flush()
        target_ids = sorted(
            await _editable_workspace_ids(session, user_id=user_id) - {workspace_id},
            key=str,
        )
        if target_ids:
            await session.execute(
                pg_insert(RssSource)
                .values(
                    [
                        _clone_values(
                            source,
                            workspace_id=target_id,
                            user_id=user_id,
                            now=now,
                        )
                        for target_id in target_ids
                    ]
                )
                .on_conflict_do_nothing()
            )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ApiError(409, "RSS_SOURCE_EXISTS", "这个 RSS 地址已经添加过了") from exc
    await session.refresh(source)
    return RssSourceOut.model_validate(source, from_attributes=True)


async def sync_user_sources_to_workspace(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
) -> int:
    """把当前用户在其他工作区创建的订阅补齐到指定工作区。

    为什么需要这一步：

    - 功能上线前已有的源没有副本；
    - 新建工作区时不会主动知道用户过去的订阅；
    - 用户只在某些工作区有写权限时，创建时的批量同步会跳过那些只读工作区。

    这里只补缺失的副本，不覆盖已有行，不复制采集状态。返回本次补入的行数。
    """
    editable_ids = await _editable_workspace_ids(session, user_id=user_id)
    if workspace_id not in editable_ids:
        return 0

    member_ids = await _active_member_workspace_ids(session, user_id=user_id)
    if not member_ids:
        return 0

    templates = (
        await session.execute(
            select(RssSource)
            .where(
                RssSource.created_by == user_id,
                RssSource.workspace_id.in_(member_ids),
            )
            .order_by(RssSource.updated_at.desc(), RssSource.id.desc())
        )
    ).scalars().all()
    if not templates:
        return 0

    existing_rows = (
        await session.execute(
            select(RssSource.share_group_id, RssSource.url).where(
                RssSource.workspace_id == workspace_id
            )
        )
    ).all()
    existing_groups = {group_id for group_id, _ in existing_rows}
    existing_urls = {url for _, url in existing_rows}

    # 同一 URL 只选最新的一份配置，避免老数据在多个工作区各自成组后重复补入。
    by_url: dict[str, RssSource] = {}
    for template in templates:
        by_url.setdefault(template.url, template)

    now = _now()
    values: list[dict[str, Any]] = []
    for template in by_url.values():
        if template.share_group_id in existing_groups or template.url in existing_urls:
            continue
        values.append(
            _clone_values(
                template,
                workspace_id=workspace_id,
                user_id=user_id,
                now=now,
            )
        )
        existing_groups.add(template.share_group_id)
        existing_urls.add(template.url)

    if not values:
        return 0
    await session.execute(pg_insert(RssSource).values(values).on_conflict_do_nothing())
    await session.commit()
    return len(values)


async def update_source(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID,
    payload: RssSourceUpdate,
    user_id: UUID | None = None,
) -> RssSourceOut:
    source = (
        await session.execute(
            select(RssSource)
            .where(RssSource.id == source_id, RssSource.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if source is None:
        raise ApiError(404, "RSS_SOURCE_NOT_FOUND", "RSS 源不存在")

    fields = payload.model_fields_set
    now = _now()
    url_changed = "url" in fields and payload.url is not None and payload.url != source.url
    interval_changed = (
        "fetch_interval_minutes" in fields
        and payload.fetch_interval_minutes is not None
        and payload.fetch_interval_minutes != source.fetch_interval_minutes
    )

    if "name" in fields and payload.name is not None:
        source.name = payload.name.strip()
    if "url" in fields and payload.url is not None:
        source.url = payload.url
    if "site_url" in fields:
        source.site_url = payload.site_url
    if "category" in fields:
        source.category = payload.category.strip() if payload.category else None
    if "source_platform" in fields and payload.source_platform is not None:
        source.source_platform = payload.source_platform.strip().upper()
    if "feed_kind" in fields and payload.feed_kind is not None:
        source.feed_kind = payload.feed_kind
    if "include_keywords" in fields and payload.include_keywords is not None:
        source.include_keywords = payload.include_keywords
    if "exclude_keywords" in fields and payload.exclude_keywords is not None:
        source.exclude_keywords = payload.exclude_keywords
    if interval_changed and payload.fetch_interval_minutes is not None:
        source.fetch_interval_minutes = payload.fetch_interval_minutes

    minimum = 10 if source.feed_kind == "HOT_LIST" else 60
    if source.fetch_interval_minutes < minimum:
        raise ApiError(
            422,
            "RSS_INTERVAL_TOO_SHORT",
            f"{source.feed_kind} 源的最小抓取间隔是 {minimum} 分钟",
        )

    if url_changed:
        # 换地址后旧的 ETag / Last-Modified 不再代表新源，必须清掉；
        # 失败计数也归零，否则新地址会被旧地址的失败历史直接推进暂停。
        source.feed_title = None
        source.etag = None
        source.last_modified = None
        source.consecutive_failures = 0
        source.auto_paused = False
        source.last_error = None
        if source.status == "ACTIVE":
            source.next_run_at = now

    if "status" in fields and payload.status is not None:
        source.status = payload.status
        if payload.status == "ACTIVE":
            source.auto_paused = False
            source.consecutive_failures = 0
            source.last_error = None
            source.next_run_at = now
        else:
            source.auto_paused = False
            source.next_run_at = now + timedelta(minutes=source.fetch_interval_minutes)

    if (interval_changed or url_changed) and source.status == "ACTIVE":
        source.next_run_at = now + timedelta(minutes=source.fetch_interval_minutes)

    # 只有源创建者本人在自己的其他可编辑工作区里的副本才跟随修改。
    # 别的成员在共享工作区改源，不会越权改到创建者的其他租户。
    if user_id is not None and source.created_by == user_id:
        editable_ids = await _editable_workspace_ids(session, user_id=user_id)
        if editable_ids:
            siblings = (
                await session.execute(
                    select(RssSource)
                    .where(
                        RssSource.share_group_id == source.share_group_id,
                        RssSource.created_by == user_id,
                        RssSource.workspace_id.in_(editable_ids),
                        RssSource.id != source.id,
                    )
                    .with_for_update()
                )
            ).scalars().all()
            for sibling in siblings:
                _copy_shared_fields(
                    sibling,
                    source,
                    fields=fields,
                    now=now,
                    url_changed=url_changed,
                )
                if (interval_changed or url_changed) and sibling.status == "ACTIVE":
                    sibling.next_run_at = now + timedelta(minutes=sibling.fetch_interval_minutes)

    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ApiError(409, "RSS_SOURCE_EXISTS", "这个 RSS 地址已经添加过了") from exc
    await session.refresh(source)
    return RssSourceOut.model_validate(source, from_attributes=True)


async def delete_source(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID,
    user_id: UUID | None = None,
) -> None:
    source = await get_source(session, workspace_id=workspace_id, source_id=source_id)
    if user_id is not None and source.created_by == user_id:
        editable_ids = await _editable_workspace_ids(session, user_id=user_id)
        if editable_ids:
            await session.execute(
                delete(RssSource).where(
                    RssSource.share_group_id == source.share_group_id,
                    RssSource.created_by == user_id,
                    RssSource.workspace_id.in_(editable_ids),
                )
            )
            await session.commit()
            return
    await session.delete(source)
    await session.commit()


async def enqueue_source(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID,
    trigger: str = "MANUAL",
    created_by: UUID | None = None,
) -> TaskOut:
    source = await get_source(session, workspace_id=workspace_id, source_id=source_id)
    now = _now()
    if (
        trigger == "MANUAL"
        and source.last_run_at is not None
        and now - source.last_run_at < timedelta(seconds=settings.rss_manual_cooldown_seconds)
    ):
        raise ApiError(409, "RSS_SOURCE_COOLDOWN", "刚抓取过，请稍后再试")
    payload = TaskCreate(
        task_type=COLLECT_TASK_TYPE,
        priority=5,
        input={
            "source_id": str(source.id),
            "trigger": trigger,
            "force": True,
        },
        # 同一分钟内重复点击只产生一条手动任务；定时任务另有自己的键。
        dedup_key=f"rss:manual:{source.id}:{int(now.timestamp() // 60)}",
    )
    return await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=payload,
        created_by=created_by,
    )


async def list_runs(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID | None = None,
    status: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> tuple[list[RssRunOut], str | None]:
    stmt = (
        select(RssFetchRun, RssSource.name)
        .join(RssSource, RssSource.id == RssFetchRun.source_id)
        .where(RssFetchRun.workspace_id == workspace_id)
    )
    if source_id is not None:
        stmt = stmt.where(RssFetchRun.source_id == source_id)
    if status:
        stmt = stmt.where(RssFetchRun.status == status)
    if cursor:
        cursor_ts, cursor_id = decode_cursor(cursor)
        stmt = stmt.where(tuple_(RssFetchRun.started_at, RssFetchRun.id) < (cursor_ts, cursor_id))
    stmt = stmt.order_by(RssFetchRun.started_at.desc(), RssFetchRun.id.desc()).limit(limit + 1)
    rows = (await session.execute(stmt)).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = (
        encode_cursor(rows[-1][0].started_at, rows[-1][0].id) if has_more and rows else None
    )
    return (
        [
            RssRunOut(
                id=run.id,
                source_id=run.source_id,
                source_name=source_name,
                task_id=run.task_id,
                trigger_type=cast(RssTriggerType, run.trigger_type),
                status=cast(RssRunStatus, run.status),
                started_at=run.started_at,
                finished_at=run.finished_at,
                duration_ms=run.duration_ms,
                http_status=run.http_status,
                item_count=run.item_count,
                inserted_count=run.inserted_count,
                updated_count=run.updated_count,
                skipped_count=run.skipped_count,
                error_code=run.error_code,
                error_message=run.error_message,
                detail=run.detail,
            )
            for run, source_name in rows
        ],
        next_cursor,
    )


async def stats(session: AsyncSession, *, workspace_id: UUID) -> RssStatsOut:
    now = _now()
    since = now - timedelta(hours=24)

    source_row = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(RssSource.status == "ACTIVE"),
                func.count().filter(RssSource.status == "PAUSED"),
                func.count().filter(
                    RssSource.status == "ACTIVE",
                    RssSource.next_run_at <= now,
                ),
                func.count().filter(RssSource.consecutive_failures > 0),
                func.max(RssSource.last_run_at),
                func.max(RssSource.last_success_at),
            ).where(RssSource.workspace_id == workspace_id)
        )
    ).one()
    total = int(source_row[0] or 0)
    active = int(source_row[1] or 0)
    paused = int(source_row[2] or 0)
    due = int(source_row[3] or 0)
    failing = int(source_row[4] or 0)

    task_rows = (
        await session.execute(
            select(Task.status, func.count())
            .where(
                Task.workspace_id == workspace_id,
                Task.task_type == COLLECT_TASK_TYPE,
                Task.status.in_(_ACTIVE_TASK_STATUSES),
            )
            .group_by(Task.status)
        )
    ).all()
    by_task_status = {status: int(count) for status, count in task_rows}
    tasks_queued = by_task_status.get(TaskStatus.PENDING, 0) + by_task_status.get(
        TaskStatus.READY, 0
    )
    tasks_running = by_task_status.get(TaskStatus.RUNNING, 0) + by_task_status.get(
        TaskStatus.RETRYING, 0
    )

    # 最近一次运行的错误作为标量子查询随 24h 汇总一起返回，避免为了一个
    # 标量再串行往返一次。取最近一次运行而不是最近一次失败：恢复后面板
    # 不应继续展示旧错误。
    latest_error = (
        select(RssFetchRun.error_message)
        .where(RssFetchRun.workspace_id == workspace_id)
        .order_by(RssFetchRun.started_at.desc(), RssFetchRun.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    run_row = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(RssFetchRun.status == "SUCCEEDED"),
                func.count().filter(RssFetchRun.status == "FAILED"),
                func.coalesce(func.sum(RssFetchRun.item_count), 0),
                func.coalesce(func.sum(RssFetchRun.inserted_count), 0),
                latest_error,
            ).where(
                RssFetchRun.workspace_id == workspace_id,
                RssFetchRun.started_at >= since,
            )
        )
    ).one()

    last_error = run_row[5]

    return RssStatsOut(
        sources_total=total,
        sources_active=active,
        sources_paused=paused,
        sources_due=due,
        sources_failing=failing,
        tasks_queued=tasks_queued,
        tasks_running=tasks_running,
        runs_24h=int(run_row[0] or 0),
        runs_succeeded_24h=int(run_row[1] or 0),
        runs_failed_24h=int(run_row[2] or 0),
        items_24h=int(run_row[3] or 0),
        inserted_24h=int(run_row[4] or 0),
        last_run_at=source_row[5],
        last_success_at=source_row[6],
        last_error=last_error,
    )


# ---------------------------------------------------------------- worker 侧


async def start_run(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID,
    task_id: UUID,
    trigger_type: str,
) -> UUID:
    run = RssFetchRun(
        workspace_id=workspace_id,
        source_id=source_id,
        task_id=task_id,
        trigger_type=trigger_type,
        status="RUNNING",
    )
    session.add(run)
    await session.commit()
    await session.refresh(run)
    return run.id


async def finish_run_success(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID,
    run_id: UUID,
    started_at: datetime,
    http_status: int,
    item_count: int,
    inserted_count: int,
    updated_count: int,
    skipped_count: int,
    feed_title: str | None,
    site_url: str | None,
    latest_item_at: datetime | None,
    etag: str | None,
    last_modified: str | None,
    detail: dict[str, Any] | None,
) -> None:
    now = _now()
    run = await session.get(RssFetchRun, run_id)
    source = await session.get(RssSource, source_id)
    if run is None or source is None:
        # 源可能在采集途中被删除；事件已经写进本事务，仍然要提交，
        # 否则用户刚看到的新材料会被一起回滚。
        await session.commit()
        return
    run.status = "SUCCEEDED"
    run.finished_at = now
    run.duration_ms = int((now - started_at).total_seconds() * 1000)
    run.http_status = http_status
    run.item_count = item_count
    run.inserted_count = inserted_count
    run.updated_count = updated_count
    run.skipped_count = skipped_count
    run.error_code = None
    run.error_message = None
    run.detail = detail

    source.last_run_at = now
    source.last_success_at = now
    source.last_http_status = http_status
    source.last_error = None
    source.consecutive_failures = 0
    if feed_title:
        source.feed_title = feed_title
    if site_url and not source.site_url:
        source.site_url = site_url
    if latest_item_at and (source.last_item_at is None or latest_item_at > source.last_item_at):
        source.last_item_at = latest_item_at
    # 200 响应没带 ETag 时要把旧值清掉；保留旧值会让下一轮条件 GET
    # 拿一个服务端已经不认的指纹，304 判断失去意义。
    source.etag = etag
    source.last_modified = last_modified
    if source.auto_paused:
        # 自动暂停后手工补跑成功：源已恢复，可以回到定时调度。
        source.status = "ACTIVE"
        source.auto_paused = False
        source.next_run_at = now + timedelta(minutes=source.fetch_interval_minutes)
    await session.commit()


async def finish_run_failure(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID,
    run_id: UUID,
    started_at: datetime,
    error_code: str,
    error_message: str,
    http_status: int | None,
    auto_pause_after: int,
) -> None:
    now = _now()
    run = await session.get(RssFetchRun, run_id)
    source = await session.get(RssSource, source_id)
    if run is None or source is None:
        return
    run.status = "FAILED"
    run.finished_at = now
    run.duration_ms = int((now - started_at).total_seconds() * 1000)
    run.http_status = http_status
    run.error_code = error_code
    run.error_message = error_message[:2000]

    source.last_run_at = now
    source.last_http_status = http_status
    source.last_error = error_message[:1000]
    source.consecutive_failures += 1
    if auto_pause_after > 0 and source.consecutive_failures >= auto_pause_after:
        source.status = "PAUSED"
        source.auto_paused = True
    await session.commit()


async def mark_run_skipped(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID,
    run_id: UUID,
    reason: str,
) -> None:
    now = _now()
    run = await session.get(RssFetchRun, run_id)
    if run is None:
        return
    run.status = "SKIPPED"
    run.finished_at = now
    run.detail = {"reason": reason}
    await session.commit()


async def fail_stale_runs(session: AsyncSession, *, older_than_minutes: int = 30) -> int:
    """把超过时限仍在 RUNNING 的运行记录标成失败。

    worker 在执行中被杀时，run 行没有机会收尾；任务本身会被租约回收，
    但监控面板不该永远显示一条「正在采集」。这里只修观测记录，不增加源失败
    计数 —— 进程中断不是对方站点的错。
    """
    cutoff = _now() - timedelta(minutes=older_than_minutes)
    result = cast(
        CursorResult[Any],
        await session.execute(
            update(RssFetchRun)
            .where(RssFetchRun.status == "RUNNING", RssFetchRun.started_at < cutoff)
            .values(
                status="FAILED",
                finished_at=_now(),
                error_code="STALE_RUN",
                error_message="采集进程中断，运行超时",
            )
        ),
    )
    await session.commit()
    return int(result.rowcount or 0)


def _source_platform(source: RssSource) -> str:
    configured = (source.source_platform or "").strip().upper()
    if configured and configured != "RSS":
        return configured
    text = f"{source.name} {source.url}".lower()
    if "zhihu" in text:
        return "ZHIHU"
    if "weibo" in text:
        return "WEIBO"
    if "wechat" in text or "anyfeeder.com/weixin" in text:
        return "WECHAT"
    return "RSS"


async def bulk_upsert_events(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source: RssSource,
    feed_title: str | None,
    items: list[FeedItem],
) -> tuple[int, int]:
    """把 feed 条目写入 external_events，返回 (新建数, 更新数)。

    同一批里按 ``external_id`` 去重后再写：Postgres 的
    ``ON CONFLICT DO UPDATE`` 不允许一条语句内两次命中同一行。
    """
    seen: set[str] = set()
    values: list[dict[str, Any]] = []
    for item in items:
        if item.external_id in seen:
            continue
        seen.add(item.external_id)
        source_kind, _ = classify(item.url or source.site_url or source.url)
        raw_payload: dict[str, Any] = {
            "rss_source_id": str(source.id),
            "feed_title": feed_title or source.name,
        }
        if item.author:
            raw_payload["author"] = item.author
        if item.categories:
            raw_payload["categories"] = list(item.categories)
        values.append(
            {
                "workspace_id": workspace_id,
                "source_type": "RSS",
                "source_kind": source_kind,
                "source_platform": _source_platform(source),
                "feed_kind": source.feed_kind,
                "external_id": item.external_id,
                "title": item.title,
                "summary": item.summary,
                "url": item.url,
                "source_published_at": item.published_at,
                "heat_rank": len(values) + 1 if source.feed_kind == "HOT_LIST" else None,
                "heat_value": None,
                "engagement": {},
                "raw_payload": raw_payload,
                "rss_source_id": source.id,
            }
        )
    if not values:
        return 0, 0

    base = pg_insert(ExternalEvent).values(values)
    stmt: Any = base.on_conflict_do_update(
        index_elements=[
            ExternalEvent.workspace_id,
            ExternalEvent.source_type,
            ExternalEvent.external_id,
        ],
        set_={
            "title": base.excluded.title,
            "summary": func.coalesce(base.excluded.summary, ExternalEvent.summary),
            "url": func.coalesce(base.excluded.url, ExternalEvent.url),
            "source_published_at": func.coalesce(
                base.excluded.source_published_at, ExternalEvent.source_published_at
            ),
            "raw_payload": func.coalesce(base.excluded.raw_payload, ExternalEvent.raw_payload),
            "rss_source_id": func.coalesce(
                ExternalEvent.rss_source_id, base.excluded.rss_source_id
            ),
            "source_platform": func.coalesce(
                base.excluded.source_platform, ExternalEvent.source_platform
            ),
            "feed_kind": func.coalesce(base.excluded.feed_kind, ExternalEvent.feed_kind),
            "heat_rank": func.coalesce(base.excluded.heat_rank, ExternalEvent.heat_rank),
        },
    ).returning(
        ExternalEvent.id,
        ExternalEvent.title,
        ExternalEvent.summary,
        literal_column("xmax = 0").label("inserted"),
    )
    rows = (await session.execute(stmt)).all()
    inserted_rows = [(row.id, row.title, row.summary) for row in rows if bool(row.inserted)]
    if inserted_rows:
        # 只向量化本轮新建的行；失败不阻断采集（函数内部吞异常并记日志）。
        await event_embedding.embed_rows(
            session, workspace_id=workspace_id, rows=inserted_rows
        )
    inserted = len(inserted_rows)
    return inserted, len(rows) - inserted


async def purge_terminal_tasks(
    session: AsyncSession,
    *,
    success_hours: int = 6,
    failure_days: int = 7,
    batch_size: int = 2000,
) -> int:
    """清理已完成的 RSS 采集任务。

    长期审计真相是 ``rss_fetch_runs``；``collect_rss`` 任务行只负责队列与短期
    排障。分批删除避免一次性删几万行时触发 statement_timeout，并要求
    rss_fetch_runs.task_id 有索引，否则每次 SET NULL 都会全表扫抓取记录。
    """
    now = _now()
    conditions = (
        Task.task_type == COLLECT_TASK_TYPE,
        Task.completed_at.is_not(None),
        or_(
            and_(
                Task.status == TaskStatus.SUCCEEDED,
                Task.completed_at < now - timedelta(hours=max(1, success_hours)),
            ),
            and_(
                Task.status.in_((TaskStatus.FAILED, TaskStatus.CANCELLED)),
                Task.completed_at < now - timedelta(days=max(1, failure_days)),
            ),
        ),
    )
    removed = 0
    size = max(1, batch_size)
    while True:
        ids = list(
            (
                await session.execute(
                    select(Task.id)
                    .where(*conditions)
                    .order_by(Task.completed_at.asc(), Task.id.asc())
                    .limit(size)
                )
            )
            .scalars()
            .all()
        )
        if not ids:
            break
        result = await session.execute(
            delete(Task)
            .where(Task.id.in_(ids))
            .execution_options(synchronize_session=False)
        )
        await session.commit()
        removed += int(getattr(result, "rowcount", 0) or 0)
        if len(ids) < size:
            break
    return removed


async def enqueue_due(
    session: AsyncSession,
    *,
    workspace_id: UUID | None = None,
    limit: int = 20,
    trigger_type: str = "SCHEDULE",
) -> RssCollectDueOut:
    """把到期 ACTIVE 源按工作区合并成批量 collect_rss 任务。

    ``FOR UPDATE SKIP LOCKED`` 保证多 worker 不重复领取，先推进 next_run_at
    再插任务。一个工作区一次最多 limit 个源共用一个任务，把高频 RSS 调度从
    「每源每轮一行任务」压缩成「每工作区每批一行任务」。
    """
    now = _now()
    due_stmt = select(RssSource).where(RssSource.status == "ACTIVE", RssSource.next_run_at <= now)
    if workspace_id is not None:
        due_stmt = due_stmt.where(RssSource.workspace_id == workspace_id)
    sources = (
        (
            await session.execute(
                due_stmt.order_by(RssSource.next_run_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    if not sources:
        await session.commit()
        return RssCollectDueOut(enqueued=0, due=0)

    grouped: dict[UUID, list[RssSource]] = {}
    scheduled_by_source: dict[UUID, datetime] = {}
    for source in sources:
        scheduled_by_source[source.id] = source.next_run_at
        source.next_run_at = now + timedelta(minutes=source.fetch_interval_minutes)
        grouped.setdefault(source.workspace_id, []).append(source)

    enqueued = 0
    for target_workspace, group in grouped.items():
        first = group[0]
        source_ids = [source.id for source in group]
        if len(source_ids) == 1:
            scheduled_for = scheduled_by_source[first.id]
            task_input = {
                "source_id": str(first.id),
                "source_ids": [str(first.id)],
                "trigger": trigger_type,
                "scheduled_for": scheduled_for.isoformat(),
                "force": False,
            }
            dedup_key = f"rss:schedule:{first.id}:{int(scheduled_for.timestamp())}"
        else:
            scheduled_for = min(scheduled_by_source[source.id] for source in group)
            batch_digest = hashlib.sha1(
                ",".join(sorted(str(item) for item in source_ids)).encode("utf-8")
            ).hexdigest()[:12]
            task_input = {
                # 保留 source_id 供现有任务查询/排障兼容，真正执行以 source_ids 为准。
                "source_id": str(first.id),
                "source_ids": [str(item) for item in source_ids],
                "trigger": trigger_type,
                "scheduled_for": scheduled_for.isoformat(),
                "force": False,
            }
            dedup_key = (
                f"rss:schedule-batch:{target_workspace}:"
                f"{int(scheduled_for.timestamp())}:{batch_digest}"
            )

        inserted = await session.scalar(
            pg_insert(Task)
            .values(
                workspace_id=target_workspace,
                task_type=COLLECT_TASK_TYPE,
                priority=0,
                input=task_input,
                dedup_key=dedup_key,
                created_by=first.created_by,
            )
            .on_conflict_do_nothing(
                index_elements=["workspace_id", "dedup_key"],
                index_where=text("dedup_key IS NOT NULL"),
            )
            .returning(Task.id)
        )
        if inserted is not None:
            enqueued += len(group)

    await session.commit()
    return RssCollectDueOut(enqueued=enqueued, due=len(sources))


async def list_items(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source_id: UUID | None = None,
    query: str | None = None,
    only_unimported: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """列出已采集的 RSS 内容，按发现时间倒序。

    ``only_unimported`` 是列表页「只看没导入的」那个开关。它过滤在 SQL 里做
    而不是前端做：一个源攒到几百条时，前端过滤等于让用户先下载全部再看。
    """
    conditions = [
        ExternalEvent.workspace_id == workspace_id,
        ExternalEvent.rss_source_id.is_not(None),
    ]
    if source_id is not None:
        conditions.append(ExternalEvent.rss_source_id == source_id)
    if only_unimported:
        conditions.append(ExternalEvent.imported_content_id.is_(None))
    if query and query.strip():
        pattern = f"%{query.strip()}%"
        conditions.append(ExternalEvent.title.ilike(pattern) | ExternalEvent.summary.ilike(pattern))

    total = int(
        await session.scalar(select(func.count()).select_from(ExternalEvent).where(*conditions))
        or 0
    )
    rows = (
        await session.execute(
            select(ExternalEvent, RssSource.name)
            .outerjoin(RssSource, RssSource.id == ExternalEvent.rss_source_id)
            .where(*conditions)
            .order_by(ExternalEvent.discovered_at.desc(), ExternalEvent.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()

    return (
        [
            {
                "id": event.id,
                "source_id": event.rss_source_id,
                "source_name": source_name,
                "title": event.title,
                "summary": event.summary,
                "url": event.url,
                "published_at": event.source_published_at,
                "discovered_at": event.discovered_at,
                "imported_content_id": event.imported_content_id,
            }
            for event, source_name in rows
        ],
        total,
    )


async def import_item(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    event_id: UUID,
) -> Any:
    """把一条 RSS 内容导入成资产。

    优先抓原文全文 —— RSS 的 ``summary`` 常常只有一句导语，拿它建资产等于
    建了一篇空稿。抓不到（源站反爬、超时、返回 4xx）时退回摘要，并在返回里
    标明用的是哪一种，否则用户会以为「这篇原文就这么短」。

    幂等：``imported_content_id`` 已有值直接返回那篇资产，不重复建。
    """
    from xing.services import ingest_service

    event = await session.scalar(
        select(ExternalEvent).where(
            ExternalEvent.id == event_id,
            ExternalEvent.workspace_id == workspace_id,
            ExternalEvent.rss_source_id.is_not(None),
        )
    )
    if event is None:
        raise ApiError(404, "RSS_ITEM_NOT_FOUND", "这条内容不存在或不属于 RSS 采集")

    if event.imported_content_id is not None:
        existing = await session.get(Content, event.imported_content_id)
        if existing is not None and existing.deleted_at is None:
            asset = await asset_service.get_asset(
                session, workspace_id=workspace_id, content_id=existing.id
            )
            chunks = int(
                await session.scalar(
                    select(func.count())
                    .select_from(ContentChunk)
                    .where(ContentChunk.content_id == existing.id)
                )
                or 0
            )
            return AssetImportOut(asset=asset, chunks=chunks)
        # 资产已被删除：清掉指针，允许重新导入。
        event.imported_content_id = None

    source_name = await session.scalar(
        select(RssSource.name).where(RssSource.id == event.rss_source_id)
    )

    if event.url:
        try:
            result = await ingest_service.import_url(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                payload=AssetUrlImport(
                    title=event.title[:300],
                    url=event.url,
                ),
            )
        except ApiError:
            result = await _import_from_summary(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                title=event.title,
                summary=event.summary,
                url=event.url,
                source_name=source_name,
            )
    else:
        result = await _import_from_summary(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            title=event.title,
            summary=event.summary,
            url=None,
            source_name=source_name,
        )

    event.imported_content_id = result.asset.id
    await session.commit()
    return result


async def _import_from_summary(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    title: str,
    summary: str | None,
    url: str | None,
    source_name: str | None,
) -> Any:
    """原文抓不到时的退路：用标题 + 摘要建一篇短资产。

    正文里写清「这是摘要，全文在原文链接」，并保留来源 —— 一篇标注了
    「只有摘要」的资产仍然可用作选题线索，而一篇假装完整的空稿会污染检索。
    """
    from xing.services import ingest_service

    body_parts = [f"来源：{source_name or 'RSS'}", f"原文：{url or '（无链接）'}"]
    if summary and summary.strip():
        body_parts.append("摘要：\n" + summary.strip())
    else:
        body_parts.append("摘要：源站没有提供摘要，也未取到原文正文。")
    body_parts.append("\n（本篇由 RSS 采集导入，仅含摘要。写稿引用前请打开原文核对。）")

    return await ingest_service.import_text(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=AssetImport(
            title=title[:300],
            text="\n\n".join(body_parts),
            asset_type="ARTICLE",
            asset_kind="SOURCE",
            # contents.source_type 是受 CHECK 约束的六个值，没有 RSS。
            # 不为此加迁移：它描述的是「怎么进来的」，渠道细节在 source_ref
            # 和正文首行的「来源：」里，扩展枚举的收益不足以牵动两处 schema。
            source_type="IMPORT",
            source_ref=url,
        ),
    )


# ---------------------------------------------------------------------------
# RSSHub 热榜源
# ---------------------------------------------------------------------------

#: 一期只接两个平台。路径来自 RSSHub 路由，实例根地址由 XING_RSSHUB_BASE 提供。
HOT_SOURCE_PRESETS: tuple[dict[str, str], ...] = (
    {
        "key": "zhihu",
        "name": "知乎热榜",
        "platform": "ZHIHU",
        "path": "/zhihu/hot",
    },
    {
        "key": "weibo",
        "name": "微博热搜",
        "platform": "WEIBO",
        "path": "/weibo/search/hot",
    },
)


def rsshub_base() -> str:
    return settings.rsshub_base.strip().rstrip("/")


def hot_source_urls() -> list[dict[str, str]]:
    base = rsshub_base()
    return [{**preset, "url": f"{base}{preset['path']}"} for preset in HOT_SOURCE_PRESETS]


async def probe_feed_url(url: str) -> tuple[bool, int | None, str | None]:
    """探测 feed 是否可用。只读，不入库。"""
    from xing.rss.fetcher import FeedFetchError, fetch_feed

    try:
        fetched = await fetch_feed(url, timeout=min(settings.rss_fetch_timeout_seconds, 10.0))
        return True, fetched.status_code, None
    except FeedFetchError as exc:
        return False, exc.status_code, str(exc)
    except Exception as exc:  # noqa: BLE001 - 探测失败原因要原样回给运营页
        return False, None, str(exc) or type(exc).__name__


async def hot_source_health() -> list[dict[str, Any]]:
    import asyncio

    if not rsshub_base():
        return [
            {
                "key": preset["key"],
                "name": preset["name"],
                "platform": preset["platform"],
                "url": "",
                "feed_kind": "HOT_LIST",
                "reachable": None,
                "http_status": None,
                "error": "未配置 XING_RSSHUB_BASE",
            }
            for preset in HOT_SOURCE_PRESETS
        ]
    urls = hot_source_urls()
    probes = await asyncio.gather(*(probe_feed_url(item["url"]) for item in urls))
    return [
        {
            **item,
            "feed_kind": "HOT_LIST",
            "reachable": reachable,
            "http_status": status,
            "error": error,
        }
        for item, (reachable, status, error) in zip(urls, probes, strict=True)
    ]


async def provision_hot_sources(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
) -> dict[str, Any]:
    """创建知乎/微博热榜源。

    不可达的实例不写成 ACTIVE：保存为 PAUSED 并写入 last_error，让运营页
    看见「已配置但实例不通」，而不是让调度器每 10 分钟打一次死地址。
    """
    if not rsshub_base():
        raise ApiError(
            409,
            "RSSHUB_NOT_CONFIGURED",
            "尚未配置 RSSHub 实例。请设置 XING_RSSHUB_BASE 后重试。",
        )
    now = _now()
    created = 0
    failed = 0
    source_rows: list[RssSource] = []
    for item in await hot_source_health():
        url = item["url"]
        existing = (
            await session.execute(
                select(RssSource).where(
                    RssSource.workspace_id == workspace_id,
                    RssSource.url == url,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            # 兼容旧的热榜地址（例如 /zhihu/hotlist）：复用同一平台的旧源，
            # 更新 URL，而不是每次换实例就多一条僵尸源。
            existing = (
                await session.execute(
                    select(RssSource)
                    .where(
                        RssSource.workspace_id == workspace_id,
                        RssSource.source_platform == item["platform"],
                        RssSource.feed_kind == "HOT_LIST",
                    )
                    .order_by(RssSource.created_at.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        reachable = bool(item["reachable"])
        if existing is None:
            source = RssSource(
                workspace_id=workspace_id,
                name=item["name"],
                url=url,
                site_url=None,
                category="热榜",
                source_platform=item["platform"],
                feed_kind="HOT_LIST",
                status="ACTIVE" if reachable else "PAUSED",
                fetch_interval_minutes=10,
                include_keywords=[],
                exclude_keywords=[],
                next_run_at=now if reachable else now + timedelta(minutes=10),
                last_error=None if reachable else item["error"],
                created_by=user_id,
            )
            session.add(source)
            created += 1
        else:
            source = existing
            if source.url != url:
                source.url = url
                source.etag = None
                source.last_modified = None
                source.feed_title = None
                source.consecutive_failures = 0
                source.auto_paused = False
            source.name = item["name"]
            source.category = "热榜"
            source.source_platform = item["platform"]
            source.feed_kind = "HOT_LIST"
            source.fetch_interval_minutes = 10
            if reachable:
                source.status = "ACTIVE"
                source.auto_paused = False
                source.consecutive_failures = 0
                source.last_error = None
                source.next_run_at = now
            else:
                source.status = "PAUSED"
                source.last_error = item["error"]
        if not reachable:
            failed += 1
        source_rows.append(source)
    await session.commit()
    out: list[RssSourceOut] = []
    for row in source_rows:
        await session.refresh(row)
        out.append(RssSourceOut.model_validate(row, from_attributes=True))
    return {"created": created, "failed": failed, "sources": out}

"""热榜的服务层：采集、查询、推进调研。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.core.errors import ApiError
from xing.hotlist.client import NewsnowClient, NewsnowError, NewsnowItem, parse_heat
from xing.hotlist.momentum import Momentum, compute_momentum
from xing.models.hotlist import HotlistItem, HotlistSnapshot, HotlistSource
from xing.schemas.event import EventIngest, SourceType
from xing.schemas.hotlist import (
    HotlistBoardOut,
    HotlistItemOut,
    HotlistPlatformOut,
    HotlistResearchOut,
)
from xing.schemas.task import TaskCreate
from xing.services import event_service, task_service

log = structlog.get_logger(__name__)

_STATUS_STALE_SECONDS = 3600


def _now() -> datetime:
    return datetime.now(UTC)


def _status(source: HotlistSource, now: datetime) -> str:
    if not source.enabled:
        return "PAUSED"
    if source.last_error and (source.last_ok_at is None or (
        source.last_run_at is not None and source.last_run_at > source.last_ok_at
    )):
        return "ERROR"
    if source.last_ok_at is None or (
        now - source.last_ok_at
    ).total_seconds() > _STATUS_STALE_SECONDS:
        return "STALE"
    return "OK"


async def list_platforms(session: AsyncSession) -> list[HotlistPlatformOut]:
    now = _now()
    counts = (
        select(HotlistItem.platform, func.count().label("item_count"))
        .group_by(HotlistItem.platform)
        .subquery()
    )
    rows = (
        await session.execute(
            select(HotlistSource, func.coalesce(counts.c.item_count, 0))
            .outerjoin(counts, counts.c.platform == HotlistSource.platform)
            .order_by(HotlistSource.sort_order, HotlistSource.platform)
        )
    ).all()
    return [
        HotlistPlatformOut(
            platform=source.platform,
            name=source.name,
            category=source.category,
            enabled=source.enabled,
            item_count=int(count),
            status=_status(source, now),
            updated_at=source.last_ok_at,
            last_error=source.last_error,
        )
        for source, count in rows
    ]


async def get_board(
    session: AsyncSession, *, platform: str, limit: int = 50
) -> HotlistBoardOut:
    source = await session.get(HotlistSource, platform)
    if source is None:
        raise ApiError(404, "HOTLIST_PLATFORM_NOT_FOUND", "热榜平台不存在")
    rows = (
        await session.execute(
            select(HotlistItem)
            .where(HotlistItem.platform == platform)
            .order_by(HotlistItem.rank)
            .limit(limit)
        )
    ).scalars().all()
    momentum = await _momentum_map(session, platform=platform, items=rows)
    items_out: list[HotlistItemOut] = []
    for item in rows:
        motion = momentum.get(item.item_key)
        items_out.append(
            HotlistItemOut(
                id=str(item.id),
                rank=item.rank,
                title=item.title,
                url=item.url,
                heat=item.heat,
                heat_text=item.heat_text,
                is_new=item.is_new,
                prev_rank=item.prev_rank,
                published_at=item.published_at,
                momentum=motion.score if motion else None,
                rank_change=motion.rank_change if motion else None,
                heat_change=motion.heat_change if motion else None,
                new_in_window=motion.new_in_window if motion else False,
            )
        )
    return HotlistBoardOut(
        platform=source.platform,
        name=source.name,
        category=source.category,
        updated_at=source.last_ok_at,
        items=items_out,
    )


async def _momentum_map(
    session: AsyncSession, *, platform: str, items: Sequence[HotlistItem]
) -> dict[str, Momentum]:
    """以 1 小时前的快照为参照，算当前榜单每条的势头。

    没有足够的参照快照（首轮采集、或历史被清理/源刚恢复）时返回空字典：
    页面宁可显示「—」，也不拿中性 0.5 假装在涨。
    """
    latest = await session.scalar(
        select(func.max(HotlistSnapshot.captured_at)).where(
            HotlistSnapshot.platform == platform
        )
    )
    if latest is None:
        return {}
    ref_time = await session.scalar(
        select(func.max(HotlistSnapshot.captured_at)).where(
            HotlistSnapshot.platform == platform,
            HotlistSnapshot.captured_at <= latest - timedelta(hours=1),
        )
    )
    if ref_time is None:
        return {}
    ref_rows = (
        await session.execute(
            select(
                HotlistSnapshot.item_key,
                HotlistSnapshot.rank,
                HotlistSnapshot.heat,
            ).where(
                HotlistSnapshot.platform == platform,
                HotlistSnapshot.captured_at == ref_time,
            )
        )
    ).all()
    ref = {key: (rank, heat) for key, rank, heat in ref_rows}
    result: dict[str, Momentum] = {}
    for item in items:
        ref_rank, ref_heat = ref.get(item.item_key, (None, None))
        result[item.item_key] = compute_momentum(
            rank=item.rank,
            heat=item.heat,
            ref_rank=ref_rank,
            ref_heat=ref_heat,
            ref_captured_at=ref_time,
        )
    return result


def _client() -> NewsnowClient:
    return NewsnowClient(
        settings.newsnow_base,
        timeout=settings.hotlist_fetch_timeout_seconds,
    )


async def _store_snapshot(
    session: AsyncSession,
    *,
    source: HotlistSource,
    items: list[NewsnowItem],
    started_at: datetime,
) -> int:
    """用本轮结果替换该平台的当前榜单，并把本轮名次追加进历史快照。

    upsert 保留 ``first_seen_at``；``prev_rank`` 取上一轮名次；
    ``is_new`` 在「上一轮没有这个 key」时为真。随后删掉本轮未出现的旧条目，
    保证页面看到的就是此刻的榜单，而不是越积越多的历史。
    ``hotlist_snapshots`` 是另一份只增不删的时序事实：当前榜可以被覆盖，
    但势头计算和回测需要「一小时前它排第几」。
    """
    previous = {
        row.item_key: row.rank
        for row in (
            await session.execute(
                select(HotlistItem).where(HotlistItem.platform == source.platform)
            )
        ).scalars()
    }

    now = _now()
    snapshot_rows: list[dict[str, object]] = []
    for index, item in enumerate(items, start=1):
        heat = parse_heat(item.heat_text)
        snapshot_rows.append(
            {
                "platform": source.platform,
                "item_key": item.key,
                "captured_at": started_at,
                "rank": index,
                "heat": heat,
                "title": item.title,
            }
        )
        stmt = pg_insert(HotlistItem).values(
            platform=source.platform,
            item_key=item.key,
            rank=index,
            prev_rank=previous.get(item.key),
            title=item.title,
            url=item.url,
            heat=heat,
            heat_text=item.heat_text,
            is_new=item.key not in previous,
            published_at=item.published_at,
            first_seen_at=now,
            last_seen_at=now,
        )
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[HotlistItem.platform, HotlistItem.item_key],
                set_={
                    "rank": stmt.excluded.rank,
                    "prev_rank": stmt.excluded.prev_rank,
                    "title": stmt.excluded.title,
                    "url": stmt.excluded.url,
                    "heat": stmt.excluded.heat,
                    "heat_text": stmt.excluded.heat_text,
                    "is_new": stmt.excluded.is_new,
                    "published_at": func.coalesce(
                        stmt.excluded.published_at, HotlistItem.published_at
                    ),
                    "last_seen_at": stmt.excluded.last_seen_at,
                },
            )
        )

    if snapshot_rows:
        await session.execute(
            pg_insert(HotlistSnapshot)
            .values(snapshot_rows)
            .on_conflict_do_nothing(
                index_elements=[
                    HotlistSnapshot.platform,
                    HotlistSnapshot.item_key,
                    HotlistSnapshot.captured_at,
                ]
            )
        )

    await session.execute(
        delete(HotlistItem).where(
            HotlistItem.platform == source.platform,
            HotlistItem.last_seen_at < started_at,
        )
    )
    retention_cutoff = now - timedelta(days=settings.hotlist_snapshot_retention_days)
    await session.execute(
        delete(HotlistSnapshot).where(
            HotlistSnapshot.platform == source.platform,
            HotlistSnapshot.captured_at < retention_cutoff,
        )
    )
    return len(items)


async def collect_platform(session: AsyncSession, platform: str) -> int:
    """采集单个平台。失败只更新源状态，不向调用方抛。"""
    source = await session.get(HotlistSource, platform)
    if source is None or not source.enabled:
        return 0

    started_at = _now()
    source.last_run_at = started_at
    try:
        items = await _client().fetch(platform)
    except NewsnowError as exc:
        source.last_error = str(exc)[:500]
        if exc.transient:
            # 服务整体不可达：不累计单源失败，2 分钟后重试。否则 newsnow
            # 重启一次就会把 12 个源全部自动停用，得人工逐个打开。
            source.next_run_at = started_at + timedelta(minutes=2)
        else:
            source.consecutive_failures += 1
            source.next_run_at = started_at + timedelta(
                minutes=settings.hotlist_default_interval_minutes
            )
            if (
                settings.hotlist_auto_pause_after_failures
                and source.consecutive_failures
                >= settings.hotlist_auto_pause_after_failures
            ):
                source.enabled = False
        await session.commit()
        log.warning(
            "hotlist.collect_failed",
            platform=platform,
            failures=source.consecutive_failures,
            error=str(exc),
        )
        return 0

    await _store_snapshot(session, source=source, items=items, started_at=started_at)
    source.consecutive_failures = 0
    source.last_error = None
    source.last_ok_at = _now()
    source.next_run_at = started_at + timedelta(
        minutes=settings.hotlist_default_interval_minutes
    )
    await session.commit()
    log.info("hotlist.collected", platform=platform, items=len(items))
    return len(items)


async def collect_due(session: AsyncSession, *, limit: int = 4) -> int:
    """把到期的源逐个采掉，返回实际采集的平台数。

    先推进 ``next_run_at`` 再放锁：即使进程在采集途中崩溃，也不会在下一个
    扫描周期重复抓同一个源。多 worker 并发时由 ``SKIP LOCKED`` 互斥。
    """
    if not settings.newsnow_base:
        return 0

    now = _now()
    due = (
        await session.execute(
            select(HotlistSource)
            .where(HotlistSource.enabled, HotlistSource.next_run_at <= now)
            .order_by(HotlistSource.next_run_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).scalars().all()
    if not due:
        await session.commit()
        return 0

    platforms = [source.platform for source in due]
    for source in due:
        source.next_run_at = now + timedelta(
            minutes=settings.hotlist_default_interval_minutes
        )
    await session.commit()

    for platform in platforms:
        await collect_platform(session, platform)
    return len(platforms)


async def research_item(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    item_id: UUID,
    user_id: UUID,
) -> HotlistResearchOut:
    """把一条热榜推进该 workspace 的调研管线。

    这是热榜与线索池**唯一**的连接点，且必须由人触发：热榜默认不进
    ``external_events``，避免娱乐八卦稀释线索质量。
    """
    item = await session.get(HotlistItem, item_id)
    if item is None:
        raise ApiError(404, "HOTLIST_ITEM_NOT_FOUND", "热榜条目不存在，可能已被新一轮榜单替换")
    source = await session.get(HotlistSource, item.platform)
    if source is None:  # 理论不可达：外键保证存在
        raise ApiError(404, "HOTLIST_PLATFORM_NOT_FOUND", "热榜平台不存在")

    created, event = await event_service.ingest(
        session,
        workspace_id=workspace_id,
        payload=EventIngest(
            source_type=cast(SourceType, source.source_type),
            external_id=f"newsnow:{item.platform}:{item.item_key}",
            title=item.title,
            url=item.url,
            summary=f"{source.name}热榜第 {item.rank} 名"
            + (f"，热度 {item.heat_text}" if item.heat_text else ""),
            source_published_at=item.published_at,
            source_platform=f"newsnow:{item.platform}",
            source_kind=source.source_kind,
            feed_kind="HOT_LIST",
            heat_rank=item.rank,
            heat_value=float(item.heat) if item.heat is not None else None,
            raw_payload={
                "platform": item.platform,
                "item_key": item.item_key,
                "rank": item.rank,
                "heat": item.heat_text,
            },
        ),
    )

    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type="expand_topics",
            priority=10,
            input={"seed_type": "event", "event_id": str(event.id)},
            assigned_agent="expander",
            dedup_key=f"hotlist-research:{item.id}",
        ),
        created_by=user_id,
    )
    return HotlistResearchOut(
        event_id=str(event.id),
        task_id=str(task.id),
        created=created,
    )

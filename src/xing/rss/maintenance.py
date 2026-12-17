"""RSS 终态任务、抓取观测与 canonical 缓存的分批清理。

这些清理只由 worker 维护协程调用（``xing_worker`` 有 DELETE 权限）；
租户内 handler 的 scoped 角色没有缓存/任务删除权限。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.rss import RssFetchRun
from xing.models.task import Task, TaskStatus
from xing.rss import feed_store

COLLECT_TASK_TYPE = "collect_rss"


def _now() -> datetime:
    return datetime.now(UTC)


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


async def purge_fetch_runs(
    session: AsyncSession,
    *,
    retention_days: int = 30,
    batch_size: int = 2000,
) -> int:
    """清理超过保留期的终态抓取观测记录。

    ``rss_fetch_runs`` 是长期审计表，但无限增长同样会拖慢监控查询。
    按月保留足够排障，按批删除避免一次删几十万行。
    """
    cutoff = _now() - timedelta(days=max(1, retention_days))
    size = max(1, batch_size)
    removed = 0
    while True:
        ids = list(
            (
                await session.execute(
                    select(RssFetchRun.id)
                    .where(
                        RssFetchRun.started_at < cutoff,
                        RssFetchRun.status != "RUNNING",
                    )
                    .order_by(RssFetchRun.started_at.asc())
                    .limit(size)
                )
            )
            .scalars()
            .all()
        )
        if not ids:
            break
        result = await session.execute(
            delete(RssFetchRun)
            .where(RssFetchRun.id.in_(ids))
            .execution_options(synchronize_session=False)
        )
        await session.commit()
        removed += int(getattr(result, "rowcount", 0) or 0)
        if len(ids) < size:
            break
    return removed


async def purge_feed_cache(
    session: AsyncSession,
    *,
    retention_days: int = 30,
) -> tuple[int, int]:
    """清理过期的 canonical feed 条目与无订阅的孤立 feed。"""
    return await feed_store.purge_feed_cache(
        session, retention_days=retention_days
    )



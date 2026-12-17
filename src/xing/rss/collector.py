"""Canonical feed 采集辅助：新鲜窗口、单飞租约、失败退避与增量分发。

与 ``rss/handler.py`` 分开，是为了让 handler 只负责一次采集的编排；
缓存语义、租约与分发水位都集中在这里，便于单独测试与复用。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import func, select

from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.models.rss import RssFeed, RssSource
from xing.rss import feed_store
from xing.rss.parser import FeedItem
from xing.services import rss_service

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class FeedSnapshot:
    feed_id: UUID
    url: str
    etag: str | None
    last_modified: str | None
    last_fetched_at: datetime | None
    last_success_at: datetime | None
    last_changed_at: datetime | None
    last_http_status: int | None
    last_error: str | None
    last_error_code: str | None
    retry_after: datetime | None
    fetch_lease_until: datetime | None

    @classmethod
    def from_feed(cls, feed: RssFeed) -> FeedSnapshot:
        return cls(
            feed_id=feed.id,
            url=feed.url,
            etag=feed.etag,
            last_modified=feed.last_modified,
            last_fetched_at=feed.last_fetched_at,
            last_success_at=feed.last_success_at,
            last_changed_at=feed.last_changed_at,
            last_http_status=feed.last_http_status,
            last_error=feed.last_error,
            last_error_code=feed.last_error_code,
            retry_after=feed.retry_after,
            fetch_lease_until=feed.fetch_lease_until,
        )


def matches(text: str, keywords: list[str]) -> bool:
    folded = text.casefold()
    return any(keyword.casefold() in folded for keyword in keywords)


def filter_items(
    items: list[FeedItem], *, include: list[str], exclude: list[str]
) -> tuple[list[FeedItem], int]:
    kept: list[FeedItem] = []
    seen: set[str] = set()
    skipped = 0
    for item in items:
        if item.external_id in seen:
            skipped += 1
            continue
        seen.add(item.external_id)
        text = f"{item.title} {item.summary or ''}"
        if include and not matches(text, include):
            skipped += 1
            continue
        if exclude and matches(text, exclude):
            skipped += 1
            continue
        kept.append(item)
    return kept, skipped


def freshness_window_seconds(min_interval_minutes: int | None) -> float:
    """共享缓存的新鲜窗口。

    调度是每个订阅各自持有 ``next_run_at``，错峰时可能相差几十分钟。
    窗口取「最短订阅间隔的 75%」：第一个到期的订阅负责抓，其余订阅在窗口内
    复用缓存；如果负责抓取的工作区被暂停，过了窗口其他订阅会重新抓取。
    手动触发（``force=True``）始终绕过这个窗口。
    """
    base = max(1.0, float(settings.rss_feed_freshness_seconds))
    if min_interval_minutes and min_interval_minutes > 0:
        return max(base, min_interval_minutes * 60.0 * 0.75)
    return base


async def min_active_interval_minutes(feed_id: UUID) -> int | None:
    async with WorkerSession() as session:
        value = await session.scalar(
            select(func.min(RssSource.fetch_interval_minutes)).where(
                RssSource.feed_id == feed_id,
                RssSource.status == "ACTIVE",
            )
        )
    return int(value) if value is not None else None


async def load_feed_snapshot(feed_id: UUID) -> FeedSnapshot | None:
    async with WorkerSession() as session:
        feed = await session.get(RssFeed, feed_id)
        return None if feed is None else FeedSnapshot.from_feed(feed)


def is_fresh(
    snapshot: FeedSnapshot, *, now: datetime, min_interval_minutes: int | None
) -> bool:
    if snapshot.last_fetched_at is None:
        return False
    window = freshness_window_seconds(min_interval_minutes)
    return (now - snapshot.last_fetched_at).total_seconds() < window


async def record_source_failure(
    *,
    workspace_id: UUID,
    source_id: UUID,
    run_id: UUID,
    started_at: datetime,
    exc: BaseException,
    code: str,
    http_status: int | None,
) -> None:
    try:
        async with WorkerSession() as session:
            await rss_service.finish_run_failure(
                session,
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                started_at=started_at,
                error_code=code,
                error_message=str(exc) or type(exc).__name__,
                http_status=http_status,
                auto_pause_after=settings.rss_auto_pause_after_failures,
            )
    except Exception:  # noqa: BLE001 - 记录失败不能盖住原始失败
        log.exception(
            "rss.failure_record_failed",
            source_id=str(source_id),
            run_id=str(run_id),
        )


async def record_feed_failure(
    *,
    feed_id: UUID,
    owner: str,
    code: str,
    message: str,
    http_status: int | None,
) -> None:
    """把 URL 级失败与退避写回 canonical feed，并尽量释放自己的租约。"""
    try:
        async with WorkerSession() as session:
            feed = await session.get(RssFeed, feed_id)
            if feed is None:
                return
            now = datetime.now(UTC)
            failures = int(feed.consecutive_failures or 0) + 1
            feed.consecutive_failures = failures
            feed.last_fetched_at = now
            feed.last_http_status = http_status
            feed.last_error = message[:2000]
            feed.last_error_code = code[:120]
            base = max(1, int(settings.rss_feed_failure_backoff_seconds))
            delay = min(base * (2 ** min(failures - 1, 5)), 1800)
            feed.retry_after = now + timedelta(seconds=delay)
            if feed.fetch_lease_owner == owner:
                feed.fetch_lease_until = None
                feed.fetch_lease_owner = None
            await session.commit()
    except Exception:  # noqa: BLE001
        log.exception("rss.feed_failure_record_failed", feed_id=str(feed_id))


async def release_feed_lease(feed_id: UUID, owner: str) -> None:
    try:
        async with WorkerSession() as session:
            await feed_store.release_lease(session, feed_id=feed_id, owner=owner)
            await session.commit()
    except Exception:  # noqa: BLE001
        log.exception("rss.lease_release_failed", feed_id=str(feed_id))


async def try_acquire_feed_lease(feed_id: UUID, owner: str) -> bool:
    async with WorkerSession() as session:
        acquired = await feed_store.try_acquire_lease(
            session,
            feed_id=feed_id,
            owner=owner,
            lease_seconds=max(10, int(settings.rss_feed_lease_seconds)),
        )
        await session.commit()
    return acquired


async def wait_for_feed_update(
    feed_id: UUID,
    *,
    baseline: datetime | None,
    timeout_seconds: float,
) -> FeedSnapshot | None:
    """等正在抓同一个 feed 的 worker 出结果；超时返回 None 交给订阅延后。"""
    deadline = datetime.now(UTC) + timedelta(seconds=max(0.5, float(timeout_seconds)))
    while True:
        snap = await load_feed_snapshot(feed_id)
        if snap is None:
            return None
        changed = snap.last_fetched_at is not None and (
            baseline is None or snap.last_fetched_at > baseline
        )
        lease_clear = snap.fetch_lease_until is None or snap.fetch_lease_until <= datetime.now(UTC)
        if changed or lease_clear:
            return snap
        if datetime.now(UTC) >= deadline:
            return None
        await asyncio.sleep(0.3)


async def defer_source(
    *,
    workspace_id: UUID,
    source_id: UUID,
    run_id: UUID,
    reason: str,
    delay_seconds: int = 120,
) -> dict[str, Any]:
    """本订阅暂时让位给正在抓取同一 feed 的 worker，不记失败、稍后再来。"""
    async with WorkerSession() as session:
        source = await session.get(RssSource, source_id)
        if source is not None:
            source.next_run_at = datetime.now(UTC) + timedelta(seconds=delay_seconds)
        await rss_service.mark_run_skipped(
            session,
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            reason=reason,
        )
    return {"source_id": str(source_id), "skipped": reason}


async def sync_source_from_feed(
    *,
    workspace_id: UUID,
    source_id: UUID,
    run_id: UUID,
    started_at: datetime,
    feed_id: UUID,
    http_status: int,
    parsed_total: int | None,
    duplicate_count: int,
    cache_hit: bool,
    extra_detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把 canonical feed 中尚未分发到本订阅的条目写进本工作区事件表。"""
    async with WorkerSession() as session:
        source = await session.get(RssSource, source_id)
        if source is None:
            raise NonRetryableError("采集期间源被删除", code="RSS_SOURCE_MISSING")
        feed = await session.get(RssFeed, feed_id)
        if feed is None:
            raise NonRetryableError("RSS feed 缓存不存在", code="RSS_FEED_MISSING")

        rows = await feed_store.load_items_for_sync(
            session,
            source=source,
            limit_initial=max(1, int(settings.rss_feed_initial_items)),
            limit_delta=max(1, int(settings.rss_feed_sync_batch)),
        )
        items = [feed_store.to_feed_item(row) for row in rows]
        kept, filtered_skipped = filter_items(
            items,
            include=list(source.include_keywords or []),
            exclude=list(source.exclude_keywords or []),
        )
        latest_item_at = max(
            (item.published_at for item in kept if item.published_at is not None),
            default=None,
        )
        inserted, updated = await rss_service.bulk_upsert_events(
            session,
            workspace_id=workspace_id,
            source=source,
            feed_title=feed.feed_title,
            items=kept,
        )
        skipped_count = filtered_skipped + duplicate_count
        item_count = parsed_total if parsed_total is not None else len(items)
        detail: dict[str, Any] = {
            "feed_id": str(feed_id),
            "feed_title": feed.feed_title,
            "source_name": source.name,
            "cache_hit": cache_hit,
        }
        if extra_detail:
            detail.update(extra_detail)
        await rss_service.finish_run_success(
            session,
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            http_status=http_status,
            item_count=item_count,
            inserted_count=inserted,
            updated_count=updated,
            skipped_count=skipped_count,
            feed_title=feed.feed_title,
            site_url=feed.site_url,
            latest_item_at=latest_item_at,
            etag=feed.etag,
            last_modified=feed.last_modified,
            detail=detail,
            feed_synced_at=feed.last_fetched_at,
        )

    log.info(
        "rss.synced",
        source_id=str(source_id),
        feed_id=str(feed_id),
        run_id=str(run_id),
        cache_hit=cache_hit,
        items=item_count,
        inserted=inserted,
        updated=updated,
        skipped=skipped_count,
    )
    result: dict[str, Any] = {
        "source_id": str(source_id),
        "run_id": str(run_id),
        "item_count": item_count,
        "inserted_count": inserted,
        "updated_count": updated,
        "skipped_count": skipped_count,
    }
    if cache_hit:
        result["cache_hit"] = True
        if extra_detail and extra_detail.get("not_modified"):
            result["not_modified"] = True
    return result


async def cached_failure(
    *,
    snapshot: FeedSnapshot,
    workspace_id: UUID,
    source_id: UUID,
    run_id: UUID,
    started_at: datetime,
) -> NonRetryableError:
    code = snapshot.last_error_code or "RSS_FEED_FAILED"
    message = snapshot.last_error or "RSS 源最近抓取失败"
    exc = NonRetryableError(f"{message}（最近一次抓取失败，退避中）", code=code)
    await record_source_failure(
        workspace_id=workspace_id,
        source_id=source_id,
        run_id=run_id,
        started_at=started_at,
        exc=exc,
        code=code,
        http_status=snapshot.last_http_status,
    )
    return exc

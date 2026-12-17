"""``collect_rss`` worker handler。

一次采集分四段：读订阅 → 取/抓 canonical feed → 分发缓存条目到工作区 → 写观测。

同一个 feed URL 会被多个工作区订阅。HTTP 抓取、条件 GET 指纹与失败退避都
收在 URL 级的 ``rss_feeds`` 上：同一窗口内只有一个 worker 真正发请求，
其他工作区的任务直接复用 ``rss_feed_items`` 缓存；每个工作区仍按自己的
关键词过滤、启用状态与 RLS 边界，把条目写入自己的 ``external_events``。

辅助逻辑（新鲜窗口、单飞租约、失败退避与增量分发）在 ``rss/collector.py``，
本模块只负责一次采集的编排。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy import func, select

from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.models.rss import RssFeed, RssSource
from xing.rss import feed_store
from xing.rss.collector import (
    cached_failure,
    defer_source,
    is_fresh,
    load_feed_snapshot,
    min_active_interval_minutes,
    record_feed_failure,
    record_source_failure,
    release_feed_lease,
    sync_source_from_feed,
    try_acquire_feed_lease,
    wait_for_feed_update,
)
from xing.rss.fetcher import FeedFetchError, fetch_feed
from xing.rss.parser import FeedParseError, ParsedFeed, parse_feed
from xing.services import rss_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

COLLECT_TASK_TYPE = "collect_rss"


async def _collect_one(
    task: TaskContext,
    *,
    source_id: UUID,
    trigger_type: str,
    force: bool,
) -> dict[str, Any]:
    async with WorkerSession() as session:
        source = await session.get(RssSource, source_id)
        if source is None or source.workspace_id != task.workspace_id:
            raise NonRetryableError("RSS 源不存在", code="RSS_SOURCE_MISSING")
        feed = await session.get(RssFeed, source.feed_id)
        if feed is None:
            # 迁移前的旧数据兜底：按 URL 补一条 canonical feed 并回填。
            feed = await feed_store.get_or_create_feed(session, url=source.url)
            source.feed_id = feed.id
        workspace_id = source.workspace_id
        feed_id = feed.id
        source_name = source.name
        source_status = source.status
        started_at = datetime.now(UTC)
        await session.commit()
        run_id = await rss_service.start_run(
            session,
            workspace_id=workspace_id,
            source_id=source_id,
            task_id=task.id,
            trigger_type=trigger_type,
        )

    if source_status != "ACTIVE" and not force:
        async with WorkerSession() as session:
            await rss_service.mark_run_skipped(
                session,
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                reason="source_paused",
            )
        return {"source_id": str(source_id), "skipped": "source_paused"}

    min_interval = await min_active_interval_minutes(feed_id)
    snapshot = await load_feed_snapshot(feed_id)
    if snapshot is None:
        raise NonRetryableError("RSS feed 缓存不存在", code="RSS_FEED_MISSING")
    now = datetime.now(UTC)
    fresh = is_fresh(snapshot, now=now, min_interval_minutes=min_interval)
    in_backoff = snapshot.retry_after is not None and snapshot.retry_after > now

    if not force and (fresh or in_backoff):
        if snapshot.last_error:
            raise await cached_failure(
                snapshot=snapshot,
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                started_at=started_at,
            )
        return await sync_source_from_feed(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            feed_id=feed_id,
            http_status=snapshot.last_http_status or 200,
            parsed_total=None,
            duplicate_count=0,
            cache_hit=True,
        )

    lease_owner = f"{task.id}:{uuid4().hex[:8]}"
    acquired = await try_acquire_feed_lease(feed_id, lease_owner)
    if not acquired:
        waited = await wait_for_feed_update(
            feed_id,
            baseline=snapshot.last_fetched_at,
            timeout_seconds=settings.rss_feed_wait_seconds,
        )
        if waited is None:
            return await defer_source(
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                reason="feed_fetch_in_progress",
            )
        if waited.last_fetched_at != snapshot.last_fetched_at:
            if waited.last_error:
                raise await cached_failure(
                    snapshot=waited,
                    workspace_id=workspace_id,
                    source_id=source_id,
                    run_id=run_id,
                    started_at=started_at,
                )
            return await sync_source_from_feed(
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                started_at=started_at,
                feed_id=feed_id,
                http_status=waited.last_http_status or 200,
                parsed_total=None,
                duplicate_count=0,
                cache_hit=True,
            )
        # 持锁者退出但没有推进抓取状态；自己再抢一次，抢不到就延后。
        acquired = await try_acquire_feed_lease(feed_id, lease_owner)
        if not acquired:
            return await defer_source(
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                reason="feed_fetch_in_progress",
            )

    # 拿到租约后重新读快照：可能上一个持锁者刚好已经完成抓取。
    snapshot = await load_feed_snapshot(feed_id)
    if snapshot is None:
        await release_feed_lease(feed_id, lease_owner)
        raise NonRetryableError("RSS feed 缓存不存在", code="RSS_FEED_MISSING")
    now = datetime.now(UTC)
    if not force and is_fresh(snapshot, now=now, min_interval_minutes=min_interval):
        await release_feed_lease(feed_id, lease_owner)
        if snapshot.last_error:
            raise await cached_failure(
                snapshot=snapshot,
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                started_at=started_at,
            )
        return await sync_source_from_feed(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            feed_id=feed_id,
            http_status=snapshot.last_http_status or 200,
            parsed_total=None,
            duplicate_count=0,
            cache_hit=True,
        )

    try:
        fetched = await fetch_feed(
            snapshot.url,
            etag=snapshot.etag,
            last_modified=snapshot.last_modified,
            timeout=settings.rss_fetch_timeout_seconds,
        )
    except NonRetryableError as exc:
        await record_feed_failure(
            feed_id=feed_id,
            owner=lease_owner,
            code=exc.code,
            message=str(exc),
            http_status=None,
        )
        await record_source_failure(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            exc=exc,
            code=exc.code,
            http_status=None,
        )
        raise
    except FeedFetchError as exc:
        code = f"RSS_HTTP_{exc.status_code}" if exc.status_code else "RSS_FETCH_ERROR"
        await record_feed_failure(
            feed_id=feed_id,
            owner=lease_owner,
            code=code,
            message=str(exc),
            http_status=exc.status_code,
        )
        await record_source_failure(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            exc=exc,
            code=code,
            http_status=exc.status_code,
        )
        if exc.status_code and 400 <= exc.status_code < 500 and exc.status_code not in (
            408,
            429,
        ):
            raise NonRetryableError(str(exc), code=code) from exc
        raise
    except Exception as exc:  # noqa: BLE001
        await record_feed_failure(
            feed_id=feed_id,
            owner=lease_owner,
            code=type(exc).__name__,
            message=str(exc),
            http_status=None,
        )
        await record_source_failure(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            exc=exc,
            code=type(exc).__name__,
            http_status=None,
        )
        raise

    if fetched.not_modified:
        try:
            async with WorkerSession() as session:
                feed = await session.get(RssFeed, feed_id)
                if feed is None:
                    raise NonRetryableError("RSS feed 缓存不存在", code="RSS_FEED_MISSING")
                db_now = await session.scalar(select(func.now()))
                if db_now is None:
                    raise RuntimeError("数据库时间不可用")
                feed.last_fetched_at = db_now
                feed.last_success_at = db_now
                feed.last_http_status = 304
                feed.last_error = None
                feed.last_error_code = None
                feed.consecutive_failures = 0
                feed.retry_after = None
                if fetched.etag:
                    feed.etag = fetched.etag
                if fetched.last_modified:
                    feed.last_modified = fetched.last_modified
                if feed.fetch_lease_owner == lease_owner:
                    feed.fetch_lease_until = None
                    feed.fetch_lease_owner = None
                await session.commit()
        except Exception as exc:  # noqa: BLE001
            await release_feed_lease(feed_id, lease_owner)
            await record_source_failure(
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                started_at=started_at,
                exc=exc,
                code=type(exc).__name__,
                http_status=304,
            )
            raise

        log.info(
            "rss.not_modified",
            source_id=str(source_id),
            feed_id=str(feed_id),
            run_id=str(run_id),
        )
        try:
            return await sync_source_from_feed(
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                started_at=started_at,
                feed_id=feed_id,
                http_status=304,
                parsed_total=None,
                duplicate_count=0,
                cache_hit=True,
                extra_detail={"not_modified": True, "source_name": source_name},
            )
        except NonRetryableError as exc:
            await record_source_failure(
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                started_at=started_at,
                exc=exc,
                code=exc.code,
                http_status=304,
            )
            raise
        except Exception as exc:  # noqa: BLE001
            await record_source_failure(
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                started_at=started_at,
                exc=exc,
                code=type(exc).__name__,
                http_status=304,
            )
            raise

    try:
        parsed: ParsedFeed = await asyncio.to_thread(
            parse_feed, fetched.content, feed_url=fetched.final_url
        )
    except FeedParseError as exc:
        await record_feed_failure(
            feed_id=feed_id,
            owner=lease_owner,
            code="RSS_PARSE_ERROR",
            message=str(exc),
            http_status=fetched.status_code,
        )
        await record_source_failure(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            exc=exc,
            code="RSS_PARSE_ERROR",
            http_status=fetched.status_code,
        )
        raise NonRetryableError(str(exc), code="RSS_PARSE_ERROR") from exc

    latest_item_at = max(
        (item.published_at for item in parsed.items if item.published_at is not None),
        default=None,
    )
    try:
        async with WorkerSession() as session:
            feed = await session.get(RssFeed, feed_id)
            if feed is None:
                raise NonRetryableError("RSS feed 缓存不存在", code="RSS_FEED_MISSING")
            db_now = await session.scalar(select(func.now()))
            if db_now is None:
                raise RuntimeError("数据库时间不可用")
            duplicates = await feed_store.store_items(
                session, feed_id=feed_id, items=parsed.items
            )
            feed.etag = fetched.etag
            feed.last_modified = fetched.last_modified
            if parsed.title:
                feed.feed_title = parsed.title
            if parsed.site_url and not feed.site_url:
                feed.site_url = parsed.site_url
            feed.last_changed_at = db_now
            feed.last_fetched_at = db_now
            feed.last_success_at = db_now
            feed.last_http_status = fetched.status_code
            feed.last_error = None
            feed.last_error_code = None
            feed.consecutive_failures = 0
            feed.retry_after = None
            if feed.fetch_lease_owner == lease_owner:
                feed.fetch_lease_until = None
                feed.fetch_lease_owner = None
            if latest_item_at and (
                feed.last_item_at is None or latest_item_at > feed.last_item_at
            ):
                feed.last_item_at = latest_item_at
            await session.commit()
    except Exception as exc:  # noqa: BLE001
        await release_feed_lease(feed_id, lease_owner)
        await record_source_failure(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            exc=exc,
            code=type(exc).__name__,
            http_status=fetched.status_code,
        )
        raise

    try:
        return await sync_source_from_feed(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            feed_id=feed_id,
            http_status=fetched.status_code,
            parsed_total=len(parsed.items),
            duplicate_count=duplicates,
            cache_hit=False,
            extra_detail={
                "feed_description": parsed.description,
                "source_name": source_name,
            },
        )
    except NonRetryableError as exc:
        await record_source_failure(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            exc=exc,
            code=exc.code,
            http_status=fetched.status_code,
        )
        raise
    except Exception as exc:  # noqa: BLE001
        await record_source_failure(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            exc=exc,
            code=type(exc).__name__,
            http_status=fetched.status_code,
        )
        raise


@handler(COLLECT_TASK_TYPE)
async def collect_rss(task: TaskContext) -> dict[str, Any]:
    """调度批次复用同一任务，手动触发仍走单源路径。"""
    trigger_type = str(task.input.get("trigger") or "SCHEDULE").upper()
    if trigger_type not in {"SCHEDULE", "MANUAL", "API"}:
        trigger_type = "SCHEDULE"
    force = bool(task.input.get("force"))

    raw_ids = task.input.get("source_ids")
    if isinstance(raw_ids, list) and raw_ids:
        source_ids: list[UUID] = []
        for raw in raw_ids:
            try:
                source_id = UUID(str(raw))
            except (TypeError, ValueError):
                log.warning("rss.batch_bad_source_id", value=str(raw)[:80])
                continue
            if source_id not in source_ids:
                source_ids.append(source_id)
        if not source_ids:
            raise NonRetryableError("批量任务没有合法 source_ids", code="INVALID_INPUT")

        semaphore = asyncio.Semaphore(max(1, settings.rss_fetch_concurrency))

        async def run_one(source_id: UUID) -> tuple[UUID, dict[str, Any] | BaseException]:
            async with semaphore:
                try:
                    return source_id, await _collect_one(
                        task,
                        source_id=source_id,
                        trigger_type=trigger_type,
                        force=force,
                    )
                except BaseException as exc:  # 批次内单源失败不能把其他源一起回滚
                    return source_id, exc

        outcomes = await asyncio.gather(*(run_one(source_id) for source_id in source_ids))
        succeeded = 0
        failed = 0
        results: list[dict[str, Any]] = []
        for source_id, outcome in outcomes:
            if isinstance(outcome, BaseException):
                failed += 1
                results.append(
                    {
                        "source_id": str(source_id),
                        "error": type(outcome).__name__,
                    }
                )
            else:
                succeeded += 1
                results.append({"source_id": str(source_id), **outcome})
        return {
            "batch": True,
            "total": len(source_ids),
            "succeeded": succeeded,
            "failed": failed,
            "results": results,
        }

    raw_id = task.input.get("source_id")
    if not raw_id:
        raise NonRetryableError("任务缺少 source_id 或 source_ids", code="INVALID_INPUT")
    return await _collect_one(
        task,
        source_id=UUID(str(raw_id)),
        trigger_type=trigger_type,
        force=force,
    )

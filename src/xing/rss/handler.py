"""``collect_rss`` worker handler。

一次采集分四段：读源 → 条件 GET → 解析/过滤 → upsert 到 external_events。
每段失败都先落一条 ``rss_fetch_runs``，再交给 worker 的失败分类器决定
是否重试。源连续失败达到阈值会自动暂停，避免死源每小时打一次对方站点。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog

from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.models.rss import RssSource
from xing.rss.fetcher import FeedFetchError, fetch_feed
from xing.rss.parser import FeedItem, FeedParseError, ParsedFeed, parse_feed
from xing.services import rss_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

COLLECT_TASK_TYPE = "collect_rss"


def _matches(text: str, keywords: list[str]) -> bool:
    folded = text.casefold()
    return any(keyword.casefold() in folded for keyword in keywords)


def _filter_items(
    items: tuple[FeedItem, ...], *, include: list[str], exclude: list[str]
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
        if include and not _matches(text, include):
            skipped += 1
            continue
        if exclude and _matches(text, exclude):
            skipped += 1
            continue
        kept.append(item)
    return kept, skipped


async def _record_failure(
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
        workspace_id = source.workspace_id
        url = source.url
        etag = source.etag
        last_modified = source.last_modified
        include = list(source.include_keywords or [])
        exclude = list(source.exclude_keywords or [])
        source_name = source.name
        source_status = source.status
        started_at = datetime.now(UTC)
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

    try:
        fetched = await fetch_feed(
            url,
            etag=etag,
            last_modified=last_modified,
            timeout=settings.rss_fetch_timeout_seconds,
        )
    except NonRetryableError as exc:
        await _record_failure(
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
        await _record_failure(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            exc=exc,
            code=code,
            http_status=exc.status_code,
        )
        # 4xx（除 408 / 429）重试也是同一个结果；交给调度器下个周期再试。
        if exc.status_code and 400 <= exc.status_code < 500 and exc.status_code not in (
            408,
            429,
        ):
            raise NonRetryableError(str(exc), code=code) from exc
        raise
    except Exception as exc:  # noqa: BLE001
        await _record_failure(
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
        async with WorkerSession() as session:
            await rss_service.finish_run_success(
                session,
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                started_at=started_at,
                http_status=304,
                item_count=0,
                inserted_count=0,
                updated_count=0,
                skipped_count=0,
                feed_title=None,
                site_url=None,
                latest_item_at=None,
                etag=fetched.etag,
                last_modified=fetched.last_modified,
                detail={"not_modified": True},
            )
        log.info("rss.not_modified", source_id=str(source_id), run_id=str(run_id))
        return {"source_id": str(source_id), "not_modified": True}

    try:
        parsed: ParsedFeed = await asyncio.to_thread(
            parse_feed, fetched.content, feed_url=fetched.final_url
        )
    except FeedParseError as exc:
        await _record_failure(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            exc=exc,
            code="RSS_PARSE_ERROR",
            http_status=fetched.status_code,
        )
        raise NonRetryableError(str(exc), code="RSS_PARSE_ERROR") from exc

    kept, skipped = _filter_items(
        parsed.items, include=include, exclude=exclude
    )
    latest_item_at = max(
        (item.published_at for item in kept if item.published_at is not None),
        default=None,
    )

    try:
        async with WorkerSession() as session:
            source = await session.get(RssSource, source_id)
            if source is None:
                raise NonRetryableError("采集期间源被删除", code="RSS_SOURCE_MISSING")
            inserted, updated = await rss_service.bulk_upsert_events(
                session,
                workspace_id=workspace_id,
                source=source,
                feed_title=parsed.title,
                items=kept,
            )
            await rss_service.finish_run_success(
                session,
                workspace_id=workspace_id,
                source_id=source_id,
                run_id=run_id,
                started_at=started_at,
                http_status=fetched.status_code,
                item_count=len(parsed.items),
                inserted_count=inserted,
                updated_count=updated,
                skipped_count=skipped,
                feed_title=parsed.title,
                site_url=parsed.site_url,
                latest_item_at=latest_item_at,
                etag=fetched.etag,
                last_modified=fetched.last_modified,
                detail={
                    "feed_title": parsed.title,
                    "feed_description": parsed.description,
                    "source_name": source_name,
                },
            )
    except NonRetryableError as exc:
        await _record_failure(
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
        await _record_failure(
            workspace_id=workspace_id,
            source_id=source_id,
            run_id=run_id,
            started_at=started_at,
            exc=exc,
            code=type(exc).__name__,
            http_status=fetched.status_code,
        )
        raise

    log.info(
        "rss.collected",
        source_id=str(source_id),
        run_id=str(run_id),
        items=len(parsed.items),
        inserted=inserted,
        updated=updated,
        skipped=skipped,
    )
    return {
        "source_id": str(source_id),
        "run_id": str(run_id),
        "item_count": len(parsed.items),
        "inserted_count": inserted,
        "updated_count": updated,
        "skipped_count": skipped,
    }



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

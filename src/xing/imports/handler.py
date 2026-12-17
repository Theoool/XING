"""``import_job_item`` worker handler：逐条执行批量导入。

每个条目一个任务，失败隔离；条目状态与批次计数在业务表里维护，任务状态
仍由 worker runner 独占写入。

重试语义与 runner 对齐：

- 确定性失败（解析失败、非法 URL、对象缺失等）立刻把条目标成 ``FAILED``
  并抛 ``NonRetryableError``；
- 瞬时/普通异常在仍有重试额度时把条目退回 ``PENDING`` 并保留错误原因，
  让 runner 按退避重试；额度耗尽时才落 ``FAILED``。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

import structlog
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from xing.core.config import settings
from xing.core.errors import ApiError, NonRetryableError
from xing.knowledge.parser import ParseFailed, parse_document
from xing.models.content import Content
from xing.models.event import ExternalEvent
from xing.models.import_job import ImportJob, ImportJobItem
from xing.models.rss import RssSource
from xing.rss import feed_store
from xing.rss.fetcher import ensure_public_url
from xing.schemas.asset import AssetImport, AssetUrlImport
from xing.services import import_service, ingest_service, rss_service
from xing.storage import ObjectNotFound, get_storage
from xing.worker import failures
from xing.worker.context import TaskContext
from xing.worker.db import WorkerSession
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _Snapshot:
    item_id: UUID
    job_id: UUID
    workspace_id: UUID
    user_id: UUID
    source_kind: str
    source_ref: str
    title: str | None
    storage_key: str | None
    mime: str | None
    sha256: str | None
    meta: dict[str, Any]
    options: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _Outcome:
    status: str
    content_id: UUID | None
    result: dict[str, Any]
    cleanup_key: str | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def _optional_uuid(value: Any) -> UUID | None:
    if not value:
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _safe_filename(value: str) -> str:
    name = value.replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name or "upload.bin"


def _skip(reason: str, **extra: Any) -> _Outcome:
    return _Outcome(
        status="SKIPPED",
        content_id=_optional_uuid(extra.get("content_id")),
        result={"duplicate": True, "reason": reason, **extra},
    )


async def _delete_storage(key: str) -> bool:
    try:
        await get_storage().delete(key)
        return True
    except Exception:  # noqa: BLE001 - 留待孤儿清理
        log.warning("import.item_storage_delete_failed", key=key)
        return False


async def _run_url(snapshot: _Snapshot) -> _Outcome:
    options = snapshot.options
    async with WorkerSession() as session:
        duplicate = await import_service.find_existing_url_content(
            session,
            workspace_id=snapshot.workspace_id,
            url=snapshot.source_ref,
            exclude_item_id=snapshot.item_id,
        )
        if duplicate is not None:
            return _skip(
                "already_imported",
                content_id=str(duplicate),
            )
        result = await ingest_service.import_url(
            session,
            workspace_id=snapshot.workspace_id,
            user_id=snapshot.user_id,
            payload=AssetUrlImport(
                url=snapshot.source_ref,
                title=snapshot.title,
                asset_type=options.get("asset_type") or "ARTICLE",
                asset_kind=options.get("asset_kind") or "SOURCE",
                parent_asset_id=_optional_uuid(options.get("parent_asset_id")),
                collection_id=_optional_uuid(options.get("collection_id")),
                visibility=options.get("visibility") or "WORKSPACE",
                language=options.get("language") or "zh",
            ),
        )
    return _Outcome(
        status="SUCCEEDED",
        content_id=result.asset.id,
        result={
            "asset_id": str(result.asset.id),
            "chunks": result.chunks,
            "source_url": result.asset.source_ref,
        },
    )


async def _run_file(snapshot: _Snapshot) -> _Outcome:
    if not snapshot.storage_key:
        raise NonRetryableError("文件对象缺失，请重新上传", code="UPLOAD_MISSING")
    options = snapshot.options
    filename = str(snapshot.meta.get("filename") or _safe_filename(snapshot.source_ref))
    async with WorkerSession() as session:
        if snapshot.sha256:
            duplicate = await import_service.find_existing_file_content(
                session,
                workspace_id=snapshot.workspace_id,
                sha256=snapshot.sha256,
                exclude_item_id=snapshot.item_id,
            )
            if duplicate is not None:
                outcome = _skip("already_imported", content_id=str(duplicate))
                return _Outcome(
                    status=outcome.status,
                    content_id=outcome.content_id,
                    result=outcome.result,
                    cleanup_key=snapshot.storage_key,
                )
    try:
        data = await get_storage().get(snapshot.storage_key)
    except ObjectNotFound as exc:
        raise NonRetryableError(
            "对象存储里找不到这个文件，请重新上传", code="UPLOAD_MISSING"
        ) from exc
    try:
        parsed = await asyncio.to_thread(
            parse_document, data, filename=filename, mime=snapshot.mime or ""
        )
    except ParseFailed as exc:
        raise NonRetryableError(str(exc), code="PARSE_FAILED") from exc

    title = (snapshot.title or parsed.title or _safe_filename(snapshot.source_ref)).strip()
    async with WorkerSession() as session:
        result = await ingest_service.import_text(
            session,
            workspace_id=snapshot.workspace_id,
            user_id=snapshot.user_id,
            payload=AssetImport(
                title=(title or "导入文件")[:300],
                text=parsed.text,
                asset_type=options.get("asset_type") or "ARTICLE",
                asset_kind=options.get("asset_kind") or "SOURCE",
                source_type="UPLOAD",
                source_ref=snapshot.source_ref[:2000],
                parent_asset_id=_optional_uuid(options.get("parent_asset_id")),
                collection_id=_optional_uuid(options.get("collection_id")),
                visibility=options.get("visibility") or "WORKSPACE",
                language=options.get("language") or "zh",
            ),
        )
    return _Outcome(
        status="SUCCEEDED",
        content_id=result.asset.id,
        result={
            "asset_id": str(result.asset.id),
            "chunks": result.chunks,
            "filename": filename,
            "format": parsed.kind,
        },
        cleanup_key=snapshot.storage_key,
    )


async def _run_rss_feed(snapshot: _Snapshot) -> _Outcome:
    await ensure_public_url(snapshot.source_ref)
    meta = snapshot.meta
    site_url = meta.get("site_url")
    category = meta.get("category")
    parsed = urlparse(snapshot.source_ref)
    fallback_name = (parsed.hostname or "RSS 订阅源").strip()
    name = ((snapshot.title or "").strip() or fallback_name)[:120]
    async with WorkerSession() as session:
        feed = await feed_store.get_or_create_feed(session, url=snapshot.source_ref)
        inserted_id = await session.scalar(
            pg_insert(RssSource)
            .values(
                workspace_id=snapshot.workspace_id,
                feed_id=feed.id,
                name=name,
                url=snapshot.source_ref,
                site_url=str(site_url) if site_url else None,
                category=str(category) if category else None,
                source_platform="RSS",
                feed_kind="ARTICLE",
                status="ACTIVE",
                fetch_interval_minutes=60,
                created_by=snapshot.user_id,
            )
            .on_conflict_do_nothing(index_elements=["workspace_id", "url"])
            .returning(RssSource.id)
        )
        if inserted_id is None:
            existing = await session.scalar(
                select(RssSource.id).where(
                    RssSource.workspace_id == snapshot.workspace_id,
                    RssSource.url == snapshot.source_ref,
                )
            )
            await session.commit()
            return _skip(
                "source_exists",
                rss_source_id=str(existing) if existing else None,
            )
        await session.commit()
    return _Outcome(
        status="SUCCEEDED",
        content_id=None,
        result={"rss_source_id": str(inserted_id), "created": True},
    )


async def _run_rss_item(snapshot: _Snapshot) -> _Outcome:
    try:
        event_id = UUID(snapshot.source_ref)
    except ValueError as exc:
        raise NonRetryableError("RSS 条目标识无效", code="INVALID_INPUT") from exc
    async with WorkerSession() as session:
        event = await session.get(ExternalEvent, event_id)
        if (
            event is None
            or event.workspace_id != snapshot.workspace_id
            or event.rss_source_id is None
        ):
            raise NonRetryableError("RSS 条目不存在", code="RSS_ITEM_NOT_FOUND")
        if event.imported_content_id is not None:
            alive = await session.scalar(
                select(Content.id).where(
                    Content.id == event.imported_content_id,
                    Content.workspace_id == snapshot.workspace_id,
                    Content.deleted_at.is_(None),
                )
            )
            if alive is not None:
                return _skip("already_imported", content_id=str(alive))
            event.imported_content_id = None
            await session.commit()
        result = await rss_service.import_item(
            session,
            workspace_id=snapshot.workspace_id,
            user_id=snapshot.user_id,
            event_id=event_id,
        )
    return _Outcome(
        status="SUCCEEDED",
        content_id=result.asset.id,
        result={
            "asset_id": str(result.asset.id),
            "chunks": result.chunks,
            "rss_event_id": str(event_id),
        },
    )


async def _begin_item(task: TaskContext, item_id: UUID) -> _Snapshot | dict[str, Any]:
    async with WorkerSession() as session:
        # 锁顺序统一为「先批次、后条目」：取消批次走的是同一个顺序，
        # 反过来会在并发时形成 job ↔ item 的相互等待。
        job_id = await session.scalar(
            select(ImportJobItem.job_id).where(ImportJobItem.id == item_id)
        )
        if job_id is None:
            raise NonRetryableError("导入条目不存在", code="IMPORT_ITEM_MISSING")
        job = (
            await session.execute(
                select(ImportJob)
                .where(
                    ImportJob.id == job_id,
                    ImportJob.workspace_id == task.workspace_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if job is None:
            raise NonRetryableError("导入批次不存在", code="IMPORT_JOB_MISSING")
        item = (
            await session.execute(
                select(ImportJobItem)
                .where(
                    ImportJobItem.id == item_id,
                    ImportJobItem.workspace_id == task.workspace_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if item is None:
            raise NonRetryableError("导入条目不存在", code="IMPORT_ITEM_MISSING")

        if item.status in {"SUCCEEDED", "SKIPPED", "CANCELLED", "FAILED"}:
            return {"item_id": str(item.id), "status": item.status, "skipped": True}
        if job.status == "CANCELLED" or job.cancelled_at is not None:
            now = _now()
            item.status = "CANCELLED"
            item.finished_at = now
            item.error_code = "CANCELLED"
            item.error_message = "批次已取消"
            await session.flush()
            await import_service.recalculate_job(
                session, workspace_id=task.workspace_id, job_id=job.id
            )
            await session.commit()
            return {"item_id": str(item.id), "status": "CANCELLED", "cancelled": True}

        snapshot = _Snapshot(
            item_id=item.id,
            job_id=item.job_id,
            workspace_id=item.workspace_id,
            user_id=job.created_by,
            source_kind=item.source_kind,
            source_ref=item.source_ref,
            title=item.title,
            storage_key=item.storage_key,
            mime=item.mime,
            sha256=item.sha256,
            meta=dict(item.meta or {}),
            options=dict(job.options or {}),
        )
        now = _now()
        item.status = "RUNNING"
        item.attempt = int(item.attempt or 0) + 1
        if item.started_at is None:
            item.started_at = now
        item.finished_at = None
        item.error_code = None
        item.error_message = None
        await session.flush()
        await import_service.recalculate_job(
            session, workspace_id=task.workspace_id, job_id=job.id
        )
        await session.commit()
        return snapshot


async def _finalize_success(
    task: TaskContext, snapshot: _Snapshot, outcome: _Outcome
) -> dict[str, Any]:
    async with WorkerSession() as session:
        job = (
            await session.execute(
                select(ImportJob)
                .where(
                    ImportJob.id == snapshot.job_id,
                    ImportJob.workspace_id == snapshot.workspace_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        item = (
            await session.execute(
                select(ImportJobItem)
                .where(
                    ImportJobItem.id == snapshot.item_id,
                    ImportJobItem.workspace_id == snapshot.workspace_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if item is None:
            raise NonRetryableError("导入条目已不存在", code="IMPORT_ITEM_MISSING")
        result: dict[str, Any]
        if item.status == "CANCELLED":
            result = {
                "item_id": str(snapshot.item_id),
                "status": "CANCELLED",
                "content_id": str(outcome.content_id) if outcome.content_id else None,
            }
        else:
            item.status = outcome.status
            item.content_id = outcome.content_id
            item.result = outcome.result
            item.error_code = None
            item.error_message = None
            item.finished_at = _now()
            await session.flush()
            result = {
                "item_id": str(snapshot.item_id),
                "status": outcome.status,
                "content_id": str(outcome.content_id) if outcome.content_id else None,
                "result": outcome.result,
            }
        if job is not None:
            await import_service.recalculate_job(
                session, workspace_id=snapshot.workspace_id, job_id=snapshot.job_id
            )
        await session.commit()

    if outcome.cleanup_key and await _delete_storage(outcome.cleanup_key):
        async with WorkerSession() as session:
            await session.execute(
                update(ImportJobItem)
                .where(
                    ImportJobItem.id == snapshot.item_id,
                    ImportJobItem.storage_key == outcome.cleanup_key,
                )
                .values(storage_key=None)
            )
            await session.commit()
    return result


def _classify_failure(task: TaskContext, exc: Exception) -> tuple[bool, str, str]:
    """返回 (是否终态失败,错误码,用户可读错误信息)。"""
    if isinstance(exc, NonRetryableError):
        message = str(exc) or exc.code
        return True, exc.code, message
    if isinstance(exc, ApiError):
        if exc.status_code in {408, 429, 500, 502, 503, 504}:
            terminal = task.retry_count + 1 > task.max_retries
        else:
            terminal = True
        return terminal, exc.code, exc.message
    disposition = failures.classify(exc)
    message = str(exc) or type(exc).__name__
    if disposition.permanent:
        return True, disposition.code, message
    if disposition.transient and task.grace_attempts + 1 <= settings.task_transient_grace:
        terminal = False
    else:
        terminal = task.retry_count + 1 > task.max_retries
    return terminal, disposition.code, message


async def _record_failure(
    task: TaskContext, snapshot: _Snapshot, exc: Exception
) -> tuple[bool, str, str]:
    terminal, code, message = _classify_failure(task, exc)
    async with WorkerSession() as session:
        job = (
            await session.execute(
                select(ImportJob)
                .where(
                    ImportJob.id == snapshot.job_id,
                    ImportJob.workspace_id == snapshot.workspace_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        item = (
            await session.execute(
                select(ImportJobItem)
                .where(
                    ImportJobItem.id == snapshot.item_id,
                    ImportJobItem.workspace_id == snapshot.workspace_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if item is not None and item.status not in {"SUCCEEDED", "SKIPPED", "CANCELLED"}:
            item.error_code = code
            item.error_message = message[:2000]
            if terminal:
                item.status = "FAILED"
                item.finished_at = _now()
            else:
                item.status = "PENDING"
                item.finished_at = None
            await session.flush()
        if job is not None:
            await import_service.recalculate_job(
                session, workspace_id=snapshot.workspace_id, job_id=snapshot.job_id
            )
        await session.commit()
    log.warning(
        "import.item_failed",
        item_id=str(snapshot.item_id),
        job_id=str(snapshot.job_id),
        code=code,
        terminal=terminal,
        error=message[:500],
    )
    return terminal, code, message


@handler("import_job_item")
async def import_job_item(task: TaskContext) -> dict[str, Any]:
    raw_id = task.input.get("item_id")
    if not raw_id:
        raise NonRetryableError("任务缺少 item_id", code="INVALID_INPUT")
    try:
        item_id = UUID(str(raw_id))
    except ValueError as exc:
        raise NonRetryableError("item_id 格式无效", code="INVALID_INPUT") from exc

    started = await _begin_item(task, item_id)
    if isinstance(started, dict):
        return started
    snapshot = started

    try:
        if snapshot.source_kind == "URL":
            outcome = await _run_url(snapshot)
        elif snapshot.source_kind == "FILE":
            outcome = await _run_file(snapshot)
        elif snapshot.source_kind == "RSS_FEED":
            outcome = await _run_rss_feed(snapshot)
        elif snapshot.source_kind == "RSS_ITEM":
            outcome = await _run_rss_item(snapshot)
        else:
            raise NonRetryableError(
                f"不支持的导入条目类型：{snapshot.source_kind}", code="INVALID_INPUT"
            )
    except Exception as exc:  # noqa: BLE001 - 统一落库后按 runner 语义抛出
        terminal, code, message = await _record_failure(task, snapshot, exc)
        if terminal:
            if isinstance(exc, NonRetryableError):
                raise
            raise NonRetryableError(message, code=code) from exc
        raise

    return await _finalize_success(task, snapshot, outcome)


__all__ = ["import_job_item"]

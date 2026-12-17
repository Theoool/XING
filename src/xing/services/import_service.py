"""统一批量导入服务：批次创建、进度汇总、取消、重试与孤儿对象清理。

设计目标：

- 每条输入是一个 ``import_job_items`` 行，由独立的 ``import_job_item`` 任务
  执行，天然失败隔离；
- 重复 URL / 同字节文件 / 已存在的 feed 在创建阶段或执行阶段命中后标为
  ``SKIPPED`` 并回填已有的 ``content_id`` / 元数据，不静默丢弃；
- 文件字节暂存在对象存储，worker 解析完成后清理；批次取消或超时残留的
  对象由 :func:`cleanup_orphan_storage` 兜底删除。
"""

from __future__ import annotations

import asyncio
import io
import mimetypes
import zipfile
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.knowledge.parser import MAX_BYTES
from xing.models.content import Content
from xing.models.event import ExternalEvent
from xing.models.import_job import ImportJob, ImportJobItem
from xing.models.rss import RssSource
from xing.models.taxonomy import ContentCollection
from xing.rss.parser import OpmlParseError, parse_opml
from xing.schemas.import_job import (
    MAX_BATCH_FILES,
    MAX_OPML_FEEDS,
    ImportBatchOptions,
    ImportJobDetailOut,
    ImportJobItemOut,
    ImportJobOut,
    ImportRssItemsCreate,
    ImportUrlBatchCreate,
)
from xing.schemas.task import TaskCreate
from xing.services import task_service
from xing.storage import Storage, get_storage, sha256_hex

log = structlog.get_logger(__name__)

#: ZIP 最多展开多少个文件条目。
MAX_ZIP_ENTRIES = 200
#: 一个批次内所有文件解压后的总大小上限。
MAX_BATCH_TOTAL_BYTES = 200 * 1024 * 1024
#: 上传的 ZIP 原文件大小上限。
MAX_ZIP_FILE_BYTES = MAX_BYTES
#: OPML 文件大小上限。
MAX_OPML_BYTES = 5 * 1024 * 1024

IMPORT_ITEM_TASK_TYPE = "import_job_item"
IMPORT_ITEM_PRIORITY = 5


def _now() -> datetime:
    return datetime.now(UTC)


async def _new_id(session: AsyncSession) -> UUID:
    value = await session.scalar(select(func.uuidv7()))
    if value is None:
        raise RuntimeError("数据库未返回 uuidv7()")
    return UUID(str(value))


def _skip_result(reason: str, **extra: Any) -> dict[str, Any]:
    return {"duplicate": True, "reason": reason, **extra}


def _safe_filename(name: str) -> str:
    cleaned = PurePosixPath(name.replace("\\", "/")).name.strip()
    cleaned = cleaned.replace("\x00", "")
    if not cleaned or cleaned in {".", ".."}:
        cleaned = "upload.bin"
    return cleaned[-120:]


def _storage_key(workspace_id: UUID, job_id: UUID, item_id: UUID, filename: str) -> str:
    return f"imports/{workspace_id}/{job_id}/{item_id}/{_safe_filename(filename)}"


async def _validate_targets(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    options: ImportBatchOptions,
) -> None:
    if options.parent_asset_id is not None:
        parent = await session.scalar(
            select(Content.id).where(
                Content.id == options.parent_asset_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if parent is None:
            raise ApiError(404, "PARENT_ASSET_NOT_FOUND", "父资产不存在")
    if options.collection_id is not None:
        collection = await session.scalar(
            select(ContentCollection.id).where(
                ContentCollection.id == options.collection_id,
                ContentCollection.workspace_id == workspace_id,
                ContentCollection.status == "ACTIVE",
            )
        )
        if collection is None:
            raise ApiError(404, "COLLECTION_NOT_FOUND", "集合不存在或已归档")


async def _content_alive(session: AsyncSession, *, workspace_id: UUID, content_id: UUID) -> bool:
    found = await session.scalar(
        select(Content.id).where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    return found is not None


async def find_existing_url_content(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    url: str,
    exclude_item_id: UUID | None = None,
) -> UUID | None:
    stmt = (
        select(ImportJobItem.content_id)
        .where(
            ImportJobItem.workspace_id == workspace_id,
            ImportJobItem.source_kind == "URL",
            ImportJobItem.source_ref == url,
            ImportJobItem.status.in_(("SUCCEEDED", "SKIPPED")),
            ImportJobItem.content_id.is_not(None),
        )
        .order_by(ImportJobItem.created_at.desc())
        .limit(5)
    )
    if exclude_item_id is not None:
        stmt = stmt.where(ImportJobItem.id != exclude_item_id)
    for content_id in (await session.execute(stmt)).scalars().all():
        if content_id is not None and await _content_alive(
            session, workspace_id=workspace_id, content_id=content_id
        ):
            return content_id

    existing = await session.scalar(
        select(Content.id)
        .where(
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
            Content.source_type == "URL",
            Content.source_ref == url,
        )
        .limit(1)
    )
    return existing


async def find_existing_file_content(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    sha256: str,
    exclude_item_id: UUID | None = None,
) -> UUID | None:
    stmt = (
        select(ImportJobItem.content_id)
        .where(
            ImportJobItem.workspace_id == workspace_id,
            ImportJobItem.sha256 == sha256,
            ImportJobItem.status.in_(("SUCCEEDED", "SKIPPED")),
            ImportJobItem.content_id.is_not(None),
        )
        .order_by(ImportJobItem.created_at.desc())
        .limit(5)
    )
    if exclude_item_id is not None:
        stmt = stmt.where(ImportJobItem.id != exclude_item_id)
    for content_id in (await session.execute(stmt)).scalars().all():
        if content_id is not None and await _content_alive(
            session, workspace_id=workspace_id, content_id=content_id
        ):
            return content_id
    return None


async def find_existing_rss_source(
    session: AsyncSession, *, workspace_id: UUID, url: str
) -> UUID | None:
    return await session.scalar(
        select(RssSource.id).where(
            RssSource.workspace_id == workspace_id,
            RssSource.url == url,
        )
    )


async def enqueue_item_task(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    item: ImportJobItem,
) -> UUID:
    base_key = f"import_job_item:{item.id}"
    dedup_key = await task_service.retry_aware_key(
        session, workspace_id=workspace_id, base=base_key
    )
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type=IMPORT_ITEM_TASK_TYPE,
            priority=IMPORT_ITEM_PRIORITY,
            input={"item_id": str(item.id)},
            dedup_key=dedup_key,
        ),
        created_by=user_id,
    )
    item.task_id = task.id
    return task.id


async def recalculate_job(
    session: AsyncSession, *, workspace_id: UUID, job_id: UUID
) -> ImportJob:
    """按条目状态重算批次计数与状态。调用方负责提交事务。"""
    await session.flush()
    job = (
        await session.execute(
            select(ImportJob)
            .where(ImportJob.id == job_id, ImportJob.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if job is None:
        raise ApiError(404, "IMPORT_JOB_NOT_FOUND", "导入批次不存在")

    rows = (
        await session.execute(
            select(ImportJobItem.status, func.count())
            .where(
                ImportJobItem.job_id == job_id,
                ImportJobItem.workspace_id == workspace_id,
            )
            .group_by(ImportJobItem.status)
        )
    ).all()
    counts = {status: int(count) for status, count in rows}
    pending = counts.get("PENDING", 0)
    running = counts.get("RUNNING", 0)
    succeeded = counts.get("SUCCEEDED", 0)
    skipped = counts.get("SKIPPED", 0)
    failed = counts.get("FAILED", 0)
    cancelled = counts.get("CANCELLED", 0)

    now = _now()
    job.total_items = sum(counts.values())
    job.succeeded_items = succeeded
    job.skipped_items = skipped
    job.failed_items = failed
    job.cancelled_items = cancelled

    if job.status == "CANCELLED" or job.cancelled_at is not None:
        job.status = "CANCELLED"
        job.finished_at = job.finished_at or now
    elif pending > 0 or running > 0:
        job.status = "RUNNING" if running > 0 else "QUEUED"
        if job.started_at is None and running > 0:
            job.started_at = now
        if pending > 0:
            job.finished_at = None
    else:
        if failed == 0:
            job.status = "COMPLETED"
        elif succeeded + skipped > 0:
            job.status = "PARTIAL"
        else:
            job.status = "FAILED"
        job.finished_at = job.finished_at or now

    job.updated_at = now
    return job


async def _finish_creation(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    job: ImportJob,
    pending_items: Sequence[ImportJobItem],
) -> ImportJobDetailOut:
    await session.commit()
    for item in pending_items:
        await enqueue_item_task(
            session, workspace_id=workspace_id, user_id=user_id, item=item
        )
    await session.commit()
    await recalculate_job(session, workspace_id=workspace_id, job_id=job.id)
    await session.commit()
    return await get_job(session, workspace_id=workspace_id, job_id=job.id)


async def create_url_batch(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: ImportUrlBatchCreate,
) -> ImportJobDetailOut:
    await _validate_targets(session, workspace_id=workspace_id, options=payload)
    now = _now()
    job_id = await _new_id(session)
    job = ImportJob(
        id=job_id,
        workspace_id=workspace_id,
        kind="URL_BATCH",
        status="QUEUED",
        created_by=user_id,
        # URL 清单已经逐条落在 import_job_items，不在 options 里重复存一份。
        options=payload.model_dump(mode="json", exclude={"urls"}),
        total_items=len(payload.urls),
    )
    session.add(job)
    seen: dict[str, ImportJobItem] = {}
    pending: list[ImportJobItem] = []
    for url in payload.urls:
        item_id = await _new_id(session)
        if url in seen:
            item = ImportJobItem(
                id=item_id,
                workspace_id=workspace_id,
                job_id=job_id,
                source_kind="URL",
                source_ref=url,
                status="SKIPPED",
                result=_skip_result("duplicate_in_batch", item_id=str(seen[url].id)),
                finished_at=now,
            )
        else:
            existing = await find_existing_url_content(
                session, workspace_id=workspace_id, url=url
            )
            if existing is not None:
                item = ImportJobItem(
                    id=item_id,
                    workspace_id=workspace_id,
                    job_id=job_id,
                    source_kind="URL",
                    source_ref=url,
                    status="SKIPPED",
                    content_id=existing,
                    result=_skip_result("already_imported", content_id=str(existing)),
                    finished_at=now,
                )
            else:
                item = ImportJobItem(
                    id=item_id,
                    workspace_id=workspace_id,
                    job_id=job_id,
                    source_kind="URL",
                    source_ref=url,
                    status="PENDING",
                )
                pending.append(item)
            seen[url] = item
        session.add(item)
    return await _finish_creation(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        job=job,
        pending_items=pending,
    )


def _extract_zip(data: bytes) -> list[tuple[str, str, bytes]]:
    if not data:
        raise ApiError(422, "INVALID_ZIP", "ZIP 文件为空")
    if len(data) > MAX_ZIP_FILE_BYTES:
        raise ApiError(
            413,
            "FILE_TOO_LARGE",
            f"ZIP 文件超过 {MAX_ZIP_FILE_BYTES // 1024 // 1024}MB",
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ApiError(422, "INVALID_ZIP", "不是有效的 ZIP 文件") from exc

    entries: list[tuple[str, str, bytes]] = []
    total = 0
    with archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename.replace("\\", "/")
            path = PurePosixPath(raw_name)
            if (
                path.is_absolute()
                or any(part == ".." for part in path.parts)
                or raw_name.startswith("/")
            ):
                raise ApiError(
                    422,
                    "UNSAFE_ZIP_ENTRY",
                    f"ZIP 内路径不安全：{info.filename[:160]}",
                )
            if raw_name.startswith("__MACOSX/") or path.name == ".DS_Store":
                continue
            if path.name.startswith("._"):
                continue
            if info.flag_bits & 0x1:
                raise ApiError(422, "ZIP_ENCRYPTED", "不支持加密的 ZIP 文件")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                continue
            if len(entries) >= MAX_ZIP_ENTRIES:
                raise ApiError(
                    422,
                    "ZIP_TOO_MANY_ENTRIES",
                    f"ZIP 最多支持 {MAX_ZIP_ENTRIES} 个文件",
                )
            try:
                with archive.open(info) as stream:
                    chunk = stream.read(MAX_BYTES + 1)
            except (RuntimeError, zipfile.BadZipFile, OSError) as exc:
                raise ApiError(
                    422, "INVALID_ZIP", f"无法读取 ZIP 条目 {raw_name[:120]}"
                ) from exc
            if not chunk:
                continue
            if len(chunk) > MAX_BYTES:
                raise ApiError(
                    413,
                    "FILE_TOO_LARGE",
                    f"ZIP 内文件 {raw_name[:120]} 超过 {MAX_BYTES // 1024 // 1024}MB",
                )
            total += len(chunk)
            if total > MAX_BATCH_TOTAL_BYTES:
                raise ApiError(
                    413,
                    "ZIP_TOO_LARGE",
                    f"ZIP 解压后总大小超过 {MAX_BATCH_TOTAL_BYTES // 1024 // 1024}MB",
                )
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            entries.append((raw_name, mime, chunk))
    if not entries:
        raise ApiError(422, "EMPTY_ZIP", "ZIP 里没有可导入的文件")
    return entries


async def create_file_batch(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    files: Sequence[tuple[str, str, bytes]],
    options: ImportBatchOptions,
    kind: str = "FILE_BATCH",
    source_name: str | None = None,
    max_items: int = MAX_BATCH_FILES,
    storage: Storage | None = None,
) -> ImportJobDetailOut:
    if not files:
        raise ApiError(422, "EMPTY_IMPORT", "没有可导入的文件")
    if len(files) > max_items:
        raise ApiError(422, "TOO_MANY_FILES", f"一次最多导入 {max_items} 个文件")
    total = 0
    for filename, _mime, data in files:
        if len(data) > MAX_BYTES:
            raise ApiError(
                413,
                "FILE_TOO_LARGE",
                f"文件 {_safe_filename(filename)} 超过 {MAX_BYTES // 1024 // 1024}MB",
            )
        total += len(data)
    if total > MAX_BATCH_TOTAL_BYTES:
        raise ApiError(
            413,
            "FILES_TOO_LARGE",
            f"本批文件总大小超过 {MAX_BATCH_TOTAL_BYTES // 1024 // 1024}MB",
        )
    await _validate_targets(session, workspace_id=workspace_id, options=options)

    store = storage or get_storage()
    now = _now()
    job_id = await _new_id(session)
    job = ImportJob(
        id=job_id,
        workspace_id=workspace_id,
        kind=kind,
        status="QUEUED",
        created_by=user_id,
        source_name=source_name,
        options=options.model_dump(mode="json"),
        total_items=len(files),
    )
    session.add(job)
    seen_hashes: dict[str, ImportJobItem] = {}
    pending: list[ImportJobItem] = []
    uploaded_keys: list[str] = []
    try:
        for filename, mime, data in files:
            item_id = await _new_id(session)
            digest = sha256_hex(data)
            display_name = filename or "upload.bin"
            base_meta = {"filename": _safe_filename(display_name)}
            if kind == "ZIP":
                base_meta["zip_entry"] = display_name
            if digest in seen_hashes:
                item = ImportJobItem(
                    id=item_id,
                    workspace_id=workspace_id,
                    job_id=job_id,
                    source_kind="FILE",
                    source_ref=display_name,
                    status="SKIPPED",
                    mime=mime,
                    size_bytes=len(data),
                    sha256=digest,
                    meta=base_meta,
                    result=_skip_result(
                        "duplicate_in_batch", item_id=str(seen_hashes[digest].id)
                    ),
                    finished_at=now,
                )
            else:
                existing = await find_existing_file_content(
                    session, workspace_id=workspace_id, sha256=digest
                )
                if existing is not None:
                    item = ImportJobItem(
                        id=item_id,
                        workspace_id=workspace_id,
                        job_id=job_id,
                        source_kind="FILE",
                        source_ref=display_name,
                        status="SKIPPED",
                        content_id=existing,
                        mime=mime,
                        size_bytes=len(data),
                        sha256=digest,
                        meta=base_meta,
                        result=_skip_result(
                            "already_imported", content_id=str(existing)
                        ),
                        finished_at=now,
                    )
                else:
                    key = _storage_key(workspace_id, job_id, item_id, display_name)
                    await store.put(
                        key,
                        data,
                        content_type=mime or "application/octet-stream",
                    )
                    uploaded_keys.append(key)
                    item = ImportJobItem(
                        id=item_id,
                        workspace_id=workspace_id,
                        job_id=job_id,
                        source_kind="FILE",
                        source_ref=display_name,
                        status="PENDING",
                        storage_key=key,
                        mime=mime,
                        size_bytes=len(data),
                        sha256=digest,
                        meta=base_meta,
                    )
                    pending.append(item)
                seen_hashes[digest] = item
            session.add(item)
    except BaseException:
        await session.rollback()
        for key in uploaded_keys:
            try:
                await store.delete(key)
            except Exception:  # noqa: BLE001 - 清理失败不能盖住原始异常
                log.warning("import.cleanup_failed", key=key)
        raise

    return await _finish_creation(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        job=job,
        pending_items=pending,
    )


async def create_zip_batch(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    filename: str,
    data: bytes,
    options: ImportBatchOptions,
    storage: Storage | None = None,
) -> ImportJobDetailOut:
    entries = await asyncio.to_thread(_extract_zip, data)
    return await create_file_batch(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        files=entries,
        options=options,
        kind="ZIP",
        source_name=filename or "import.zip",
        max_items=MAX_ZIP_ENTRIES,
        storage=storage,
    )


async def create_opml_job(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    filename: str,
    data: bytes,
) -> ImportJobDetailOut:
    if len(data) > MAX_OPML_BYTES:
        raise ApiError(
            413,
            "FILE_TOO_LARGE",
            f"OPML 文件超过 {MAX_OPML_BYTES // 1024 // 1024}MB",
        )
    try:
        parsed = await asyncio.to_thread(parse_opml, data)
    except OpmlParseError as exc:
        raise ApiError(422, "INVALID_OPML", str(exc)) from exc
    if not parsed.feeds:
        raise ApiError(422, "OPML_EMPTY", "OPML 里没有可导入的订阅源")
    if len(parsed.feeds) > MAX_OPML_FEEDS:
        raise ApiError(
            422, "OPML_TOO_MANY_FEEDS", f"OPML 最多支持 {MAX_OPML_FEEDS} 个订阅源"
        )

    now = _now()
    job_id = await _new_id(session)
    job = ImportJob(
        id=job_id,
        workspace_id=workspace_id,
        kind="OPML",
        status="QUEUED",
        created_by=user_id,
        source_name=filename or "subscriptions.opml",
        options={"filename": filename or "subscriptions.opml"},
        total_items=len(parsed.feeds),
    )
    session.add(job)
    existing_sources = {
        url: source_id
        for url, source_id in (
            await session.execute(
                select(RssSource.url, RssSource.id).where(
                    RssSource.workspace_id == workspace_id
                )
            )
        ).all()
    }
    seen: dict[str, ImportJobItem] = {}
    pending: list[ImportJobItem] = []
    for feed in parsed.feeds:
        item_id = await _new_id(session)
        meta: dict[str, Any] = {}
        if feed.site_url:
            meta["site_url"] = feed.site_url
        if feed.category:
            meta["category"] = feed.category
        if feed.feed_url in seen:
            item = ImportJobItem(
                id=item_id,
                workspace_id=workspace_id,
                job_id=job_id,
                source_kind="RSS_FEED",
                source_ref=feed.feed_url,
                title=feed.title[:300],
                status="SKIPPED",
                meta=meta,
                result=_skip_result(
                    "duplicate_in_batch", item_id=str(seen[feed.feed_url].id)
                ),
                finished_at=now,
            )
        elif feed.feed_url in existing_sources:
            source_id = existing_sources[feed.feed_url]
            item = ImportJobItem(
                id=item_id,
                workspace_id=workspace_id,
                job_id=job_id,
                source_kind="RSS_FEED",
                source_ref=feed.feed_url,
                title=feed.title[:300],
                status="SKIPPED",
                meta=meta,
                result=_skip_result(
                    "source_exists", rss_source_id=str(source_id)
                ),
                finished_at=now,
            )
        else:
            item = ImportJobItem(
                id=item_id,
                workspace_id=workspace_id,
                job_id=job_id,
                source_kind="RSS_FEED",
                source_ref=feed.feed_url,
                title=feed.title[:300],
                status="PENDING",
                meta=meta,
            )
            pending.append(item)
        seen[feed.feed_url] = item
        session.add(item)

    return await _finish_creation(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        job=job,
        pending_items=pending,
    )


async def create_rss_items_job(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: ImportRssItemsCreate,
) -> ImportJobDetailOut:
    requested = list(dict.fromkeys(payload.event_ids))
    events = {
        event.id: event
        for event in (
            await session.execute(
                select(ExternalEvent).where(
                    ExternalEvent.workspace_id == workspace_id,
                    ExternalEvent.id.in_(requested),
                    ExternalEvent.source_type == "RSS",
                    ExternalEvent.rss_source_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    }
    missing = [str(event_id) for event_id in requested if event_id not in events]
    if missing:
        raise ApiError(
            404,
            "RSS_ITEM_NOT_FOUND",
            "部分 RSS 条目不存在或不属于当前工作区",
            details={"missing_ids": missing},
        )

    imported_ids = {
        event.imported_content_id
        for event in events.values()
        if event.imported_content_id is not None
    }
    alive_content_ids: set[UUID] = set()
    if imported_ids:
        alive_content_ids = set(
            (
                await session.execute(
                    select(Content.id).where(
                        Content.workspace_id == workspace_id,
                        Content.id.in_(imported_ids),
                        Content.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )

    now = _now()
    job_id = await _new_id(session)
    job = ImportJob(
        id=job_id,
        workspace_id=workspace_id,
        kind="RSS_ITEMS",
        status="QUEUED",
        created_by=user_id,
        options={},
        total_items=len(payload.event_ids),
    )
    session.add(job)
    seen: dict[UUID, ImportJobItem] = {}
    pending: list[ImportJobItem] = []
    for event_id in payload.event_ids:
        event = events[event_id]
        item_id = await _new_id(session)
        meta = {"rss_source_id": str(event.rss_source_id)}
        if event.url:
            meta["url"] = event.url
        if event_id in seen:
            item = ImportJobItem(
                id=item_id,
                workspace_id=workspace_id,
                job_id=job_id,
                source_kind="RSS_ITEM",
                source_ref=str(event_id),
                title=event.title[:300] if event.title else None,
                status="SKIPPED",
                meta=meta,
                result=_skip_result(
                    "duplicate_in_batch", item_id=str(seen[event_id].id)
                ),
                finished_at=now,
            )
        elif event.imported_content_id in alive_content_ids:
            content_id = event.imported_content_id
            assert content_id is not None
            item = ImportJobItem(
                id=item_id,
                workspace_id=workspace_id,
                job_id=job_id,
                source_kind="RSS_ITEM",
                source_ref=str(event_id),
                title=event.title[:300] if event.title else None,
                status="SKIPPED",
                content_id=content_id,
                meta=meta,
                result=_skip_result(
                    "already_imported", content_id=str(content_id)
                ),
                finished_at=now,
            )
        else:
            item = ImportJobItem(
                id=item_id,
                workspace_id=workspace_id,
                job_id=job_id,
                source_kind="RSS_ITEM",
                source_ref=str(event_id),
                title=event.title[:300] if event.title else None,
                status="PENDING",
                meta=meta,
            )
            pending.append(item)
        seen[event_id] = item
        session.add(item)

    return await _finish_creation(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        job=job,
        pending_items=pending,
    )


async def list_jobs(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[ImportJobOut]:
    stmt = select(ImportJob).where(ImportJob.workspace_id == workspace_id)
    if kind:
        stmt = stmt.where(ImportJob.kind == kind)
    if status:
        stmt = stmt.where(ImportJob.status == status)
    stmt = (
        stmt.order_by(ImportJob.created_at.desc(), ImportJob.id.desc())
        .limit(limit)
        .offset(offset)
    )
    jobs = (await session.execute(stmt)).scalars().all()
    return [ImportJobOut.model_validate(job) for job in jobs]


async def get_job(
    session: AsyncSession, *, workspace_id: UUID, job_id: UUID
) -> ImportJobDetailOut:
    job = (
        await session.execute(
            select(ImportJob).where(
                ImportJob.id == job_id, ImportJob.workspace_id == workspace_id
            )
        )
    ).scalar_one_or_none()
    if job is None:
        raise ApiError(404, "IMPORT_JOB_NOT_FOUND", "导入批次不存在")
    items = (
        (
            await session.execute(
                select(ImportJobItem)
                .where(
                    ImportJobItem.job_id == job_id,
                    ImportJobItem.workspace_id == workspace_id,
                )
                .order_by(ImportJobItem.created_at, ImportJobItem.id)
            )
        )
        .scalars()
        .all()
    )
    detail = ImportJobOut.model_validate(job).model_dump()
    detail["items"] = [
        ImportJobItemOut.model_validate(item).model_dump() for item in items
    ]
    return ImportJobDetailOut.model_validate(detail)


async def _discard_storage_keys(keys: Sequence[str], storage: Storage | None = None) -> set[str]:
    store = storage or get_storage()
    deleted: set[str] = set()
    for key in keys:
        try:
            await store.delete(key)
            deleted.add(key)
        except Exception:  # noqa: BLE001 - 清理失败留给孤儿清理
            log.warning("import.storage_delete_failed", key=key)
    return deleted


async def cancel_job(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    job_id: UUID,
    storage: Storage | None = None,
) -> ImportJobDetailOut:
    job = (
        await session.execute(
            select(ImportJob)
            .where(ImportJob.id == job_id, ImportJob.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if job is None:
        raise ApiError(404, "IMPORT_JOB_NOT_FOUND", "导入批次不存在")
    if job.status == "CANCELLED":
        return await get_job(session, workspace_id=workspace_id, job_id=job_id)
    if job.status in {"COMPLETED", "PARTIAL", "FAILED"}:
        raise ApiError(
            409,
            "IMPORT_JOB_NOT_CANCELLABLE",
            "批次已经结束，无法取消",
            details={"status": job.status},
        )

    now = _now()
    items = (
        (
            await session.execute(
                select(ImportJobItem)
                .where(
                    ImportJobItem.job_id == job_id,
                    ImportJobItem.workspace_id == workspace_id,
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    task_ids: list[UUID] = []
    cancelled_items: list[tuple[UUID, str | None]] = []
    for item in items:
        if item.status != "PENDING":
            continue
        if item.task_id is not None:
            task_ids.append(item.task_id)
        item.status = "CANCELLED"
        item.finished_at = now
        item.error_code = "CANCELLED"
        item.error_message = "批次已取消"
        cancelled_items.append((item.id, item.storage_key))
    job.status = "CANCELLED"
    job.cancelled_at = now
    job.finished_at = now
    await recalculate_job(session, workspace_id=workspace_id, job_id=job_id)
    await session.commit()

    for task_id in task_ids:
        try:
            await task_service.cancel_task(
                session,
                workspace_id=workspace_id,
                task_id=task_id,
                reason="import job cancelled",
            )
        except ApiError:
            await session.rollback()

    keys = [key for _, key in cancelled_items if key]
    deleted = await _discard_storage_keys(keys, storage)
    if deleted:
        cleared_ids = [item_id for item_id, key in cancelled_items if key in deleted]
        await session.execute(
            update(ImportJobItem)
            .where(ImportJobItem.id.in_(cleared_ids))
            .values(storage_key=None)
        )
        await session.commit()

    return await get_job(session, workspace_id=workspace_id, job_id=job_id)


async def retry_failed_items(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    job_id: UUID,
) -> ImportJobDetailOut:
    job = (
        await session.execute(
            select(ImportJob)
            .where(ImportJob.id == job_id, ImportJob.workspace_id == workspace_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if job is None:
        raise ApiError(404, "IMPORT_JOB_NOT_FOUND", "导入批次不存在")
    if job.status == "CANCELLED":
        raise ApiError(409, "IMPORT_JOB_CANCELLED", "已取消的批次不能重试失败项")
    if job.status in {"QUEUED", "RUNNING"}:
        raise ApiError(409, "IMPORT_JOB_RUNNING", "批次仍在进行中")

    failed_items = (
        (
            await session.execute(
                select(ImportJobItem)
                .where(
                    ImportJobItem.job_id == job_id,
                    ImportJobItem.workspace_id == workspace_id,
                    ImportJobItem.status == "FAILED",
                )
                .order_by(ImportJobItem.created_at, ImportJobItem.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not failed_items:
        raise ApiError(409, "IMPORT_JOB_NO_FAILED_ITEMS", "没有失败项需要重试")

    for item in failed_items:
        item.status = "PENDING"
        item.error_code = None
        item.error_message = None
        item.result = None
        item.task_id = None
        item.started_at = None
        item.finished_at = None
    job.status = "QUEUED"
    job.finished_at = None
    await session.flush()
    await recalculate_job(session, workspace_id=workspace_id, job_id=job_id)
    await session.commit()

    for item in failed_items:
        await enqueue_item_task(
            session, workspace_id=workspace_id, user_id=user_id, item=item
        )
    await session.commit()
    await recalculate_job(session, workspace_id=workspace_id, job_id=job_id)
    await session.commit()
    return await get_job(session, workspace_id=workspace_id, job_id=job_id)


async def cleanup_orphan_storage(
    session: AsyncSession,
    *,
    older_than_hours: int = 24,
    storage: Storage | None = None,
) -> int:
    """清理已结束批次残留的对象存储文件。失败项保留字节以便人工重试。"""
    store = storage or get_storage()
    cutoff = _now() - timedelta(hours=older_than_hours)
    rows = (
        await session.execute(
            select(ImportJobItem.id, ImportJobItem.storage_key)
            .join(ImportJob, ImportJob.id == ImportJobItem.job_id)
            .where(
                ImportJobItem.storage_key.is_not(None),
                (
                    ImportJobItem.status.in_(("SUCCEEDED", "SKIPPED", "CANCELLED"))
                    | (ImportJob.status == "CANCELLED")
                ),
                func.coalesce(
                    ImportJobItem.finished_at, ImportJobItem.created_at
                )
                <= cutoff,
            )
        )
    ).all()
    deleted = 0
    for item_id, key in rows:
        if not key:
            continue
        try:
            await store.delete(key)
        except Exception:  # noqa: BLE001 - 单个失败不影响其它清理
            log.warning("import.orphan_delete_failed", key=key)
            continue
        await session.execute(
            update(ImportJobItem)
            .where(ImportJobItem.id == item_id)
            .values(storage_key=None)
        )
        deleted += 1
    await session.commit()
    return deleted


__all__ = [
    "IMPORT_ITEM_TASK_TYPE",
    "MAX_BATCH_TOTAL_BYTES",
    "MAX_OPML_BYTES",
    "MAX_ZIP_ENTRIES",
    "MAX_ZIP_FILE_BYTES",
    "cancel_job",
    "cleanup_orphan_storage",
    "create_file_batch",
    "create_opml_job",
    "create_rss_items_job",
    "create_url_batch",
    "create_zip_batch",
    "enqueue_item_task",
    "find_existing_file_content",
    "find_existing_rss_source",
    "find_existing_url_content",
    "get_job",
    "list_jobs",
    "recalculate_job",
    "retry_failed_items",
]

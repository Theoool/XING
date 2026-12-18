"""P2 发布确认与发布后指标采样。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.browser import (
    BrowserDevice,
    BrowserDeviceStatus,
    PlatformAccount,
    PublishJob,
    PublishJobState,
)
from xing.models.browser_collection import (
    BrowserCollectionJob,
    CollectionJobState,
    CollectionKind,
)
from xing.models.metrics import PerformanceSnapshot
from xing.models.production import Production, Publication
from xing.schemas.browser_publishing import (
    ClaimedCollectionJobOut,
    CollectionCompleteIn,
    CollectionHeartbeatIn,
    CollectionJobCreateIn,
    CollectionJobUpdateIn,
    PlatformAccountOut,
    PublishJobMarkPublishedIn,
)
from xing.services.browser_device_service import BrowserDeviceContext

COLLECTION_LEASE_SECONDS = 60
MAX_COLLECTION_ATTEMPTS = 3
_COLLECTION_SCHEDULE: tuple[tuple[str, timedelta], ...] = (
    ("1H", timedelta(hours=1)),
    ("24H", timedelta(hours=24)),
    ("72H", timedelta(hours=72)),
    ("7D", timedelta(days=7)),
)


async def mark_publish_job_published(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    job_id: UUID,
    payload: PublishJobMarkPublishedIn,
) -> tuple[PublishJob, Publication, dict[str, datetime]]:
    job = await session.scalar(
        select(PublishJob)
        .where(PublishJob.workspace_id == workspace_id, PublishJob.id == job_id)
        .with_for_update()
    )
    if job is None:
        raise ApiError(404, "PUBLISH_JOB_NOT_FOUND", "发布任务不存在")

    if job.state == PublishJobState.PUBLISHED and job.publication_id is not None:
        publication = await session.get(Publication, job.publication_id)
        if publication is not None:
            rows = list(
                (
                    await session.execute(
                        select(BrowserCollectionJob).where(
                            BrowserCollectionJob.publish_job_id == job.id
                        )
                    )
                ).scalars()
            )
            existing_schedule = {row.age_bucket: row.due_at for row in rows}
            return job, publication, existing_schedule

    if job.state != PublishJobState.AWAITING_FINAL_CLICK:
        raise ApiError(409, "PUBLISH_JOB_NOT_READY_TO_MARK", "只有待人工发布的任务可以确认已发布")

    now = datetime.now(UTC)
    published_at = payload.published_at or now
    production = await session.scalar(
        select(Production)
        .where(
            Production.content_id == job.content_id,
            Production.content_version_number == job.content_version_number,
        )
        .order_by(Production.created_at.desc())
        .limit(1)
    )
    if production is None:
        production = Production(
            workspace_id=workspace_id,
            content_id=job.content_id,
            content_version_number=job.content_version_number,
            status="SUCCEEDED",
            production_type="OTHER",
            output_uri=payload.publish_url,
            started_at=now,
            completed_at=now,
        )
        session.add(production)
        await session.flush()

    publication = Publication(
        workspace_id=workspace_id,
        production_id=production.id,
        platform=job.platform,
        platform_account_ref=str(job.platform_account_id),
        status="PUBLISHED",
        external_post_id=payload.external_post_id,
        publish_url=payload.publish_url,
        published_at=published_at,
    )
    session.add(publication)
    await session.flush()

    job.state = PublishJobState.PUBLISHED
    job.publication_id = publication.id
    job.finished_at = now
    job.retryable = False
    job.failure_category = None
    job.error_code = None
    job.error_message = None

    schedule: dict[str, datetime] = {}
    if job.platform == "WECHAT":
        for bucket, delta in _COLLECTION_SCHEDULE:
            due_at = published_at + delta
            schedule[bucket] = due_at
            session.add(
                BrowserCollectionJob(
                    workspace_id=workspace_id,
                    publication_id=publication.id,
                    publish_job_id=job.id,
                    platform_account_id=job.platform_account_id,
                    device_id=job.device_id,
                    platform=job.platform,
                    collection_kind=CollectionKind.WECHAT_POST_METRICS,
                    age_bucket=bucket,
                    due_at=due_at,
                    state=CollectionJobState.SCHEDULED,
                )
            )

    await session.commit()
    await session.refresh(job)
    await session.refresh(publication)
    return job, publication, schedule


async def _reclaim_expired_collections(session: AsyncSession, device_id: UUID) -> None:
    now = datetime.now(UTC)
    rows = list(
        (
            await session.execute(
                select(BrowserCollectionJob)
                .where(
                    BrowserCollectionJob.device_id == device_id,
                    BrowserCollectionJob.state == CollectionJobState.COLLECTING,
                    BrowserCollectionJob.lease_expires_at.is_not(None),
                    BrowserCollectionJob.lease_expires_at < now,
                )
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for row in rows:
        row.lease_id = None
        row.lease_expires_at = None
        row.heartbeat_at = None
        if row.attempt_count < MAX_COLLECTION_ATTEMPTS:
            row.state = CollectionJobState.SCHEDULED
            row.due_at = now + timedelta(minutes=5)
            row.error_code = "COLLECTION_LEASE_EXPIRED"
            row.error_message = "采样租约过期，稍后重试"
        else:
            row.state = CollectionJobState.FAILED
            row.completed_at = now
            row.error_code = "COLLECTION_LEASE_EXPIRED"
            row.error_message = "采样多次超时，已停止重试"


async def claim_next_collection(
    session: AsyncSession, device: BrowserDeviceContext
) -> ClaimedCollectionJobOut | None:
    await _reclaim_expired_collections(session, device.device_id)
    now = datetime.now(UTC)
    row = await session.scalar(
        select(BrowserCollectionJob)
        .where(
            BrowserCollectionJob.device_id == device.device_id,
            BrowserCollectionJob.state == CollectionJobState.SCHEDULED,
            BrowserCollectionJob.due_at <= now,
        )
        .order_by(BrowserCollectionJob.due_at.asc(), BrowserCollectionJob.id.asc())
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if row is None:
        await session.commit()
        return None

    publication = await session.get(Publication, row.publication_id)
    account = await session.get(PlatformAccount, row.platform_account_id)
    if publication is None or account is None or account.device_id != device.device_id:
        await session.commit()
        raise ApiError(409, "COLLECTION_TARGET_MISMATCH", "采样目标与设备不一致")

    lease_id = uuid4()
    row.state = CollectionJobState.COLLECTING
    row.lease_id = lease_id
    row.fencing_token = row.attempt_count + 1
    row.attempt_count += 1
    row.lease_expires_at = now + timedelta(seconds=COLLECTION_LEASE_SECONDS)
    row.heartbeat_at = now
    row.error_code = None
    row.error_message = None
    await session.commit()
    await session.refresh(row)

    # publication 的客户端配置在 publish job payload 中；采集器只需要标题与链接。
    job = (
        await session.scalar(select(PublishJob).where(PublishJob.id == row.publish_job_id))
        if row.publish_job_id
        else None
    )
    title = str(job.payload.get("title") or "") if job is not None else ""
    return ClaimedCollectionJobOut(
        id=row.id,
        workspace_id=row.workspace_id,
        publication_id=row.publication_id,
        collection_kind=row.collection_kind,
        age_bucket=row.age_bucket,
        due_at=row.due_at,
        lease_id=lease_id,
        fencing_token=row.fencing_token,
        lease_expires_at=row.lease_expires_at,
        publication_title=title,
        publication_url=publication.publish_url,
        account=PlatformAccountOut.model_validate(account),
    )


async def _locked_collection(
    session: AsyncSession,
    *,
    device: BrowserDeviceContext,
    collection_id: UUID,
    lease_id: UUID,
    fencing_token: int,
) -> BrowserCollectionJob:
    now = datetime.now(UTC)
    row = await session.scalar(
        select(BrowserCollectionJob)
        .where(
            BrowserCollectionJob.id == collection_id,
            BrowserCollectionJob.device_id == device.device_id,
            BrowserCollectionJob.state == CollectionJobState.COLLECTING,
            BrowserCollectionJob.lease_id == lease_id,
            BrowserCollectionJob.fencing_token == fencing_token,
            BrowserCollectionJob.lease_expires_at > now,
        )
        .with_for_update()
    )
    if row is None:
        raise ApiError(409, "COLLECTION_LEASE_LOST", "采样租约已失效")
    return row


async def heartbeat_collection(
    session: AsyncSession,
    device: BrowserDeviceContext,
    *,
    collection_id: UUID,
    payload: CollectionHeartbeatIn,
) -> datetime:
    row = await _locked_collection(
        session,
        device=device,
        collection_id=collection_id,
        lease_id=payload.lease_id,
        fencing_token=payload.fencing_token,
    )
    now = datetime.now(UTC)
    row.heartbeat_at = now
    row.lease_expires_at = now + timedelta(seconds=COLLECTION_LEASE_SECONDS)
    await session.commit()
    return row.lease_expires_at


async def complete_collection(
    session: AsyncSession,
    device: BrowserDeviceContext,
    *,
    collection_id: UUID,
    payload: CollectionCompleteIn,
) -> tuple[BrowserCollectionJob, str]:
    row = await _locked_collection(
        session,
        device=device,
        collection_id=collection_id,
        lease_id=payload.lease_id,
        fencing_token=payload.fencing_token,
    )
    now = datetime.now(UTC)
    if payload.outcome == "FAILED":
        if row.attempt_count < MAX_COLLECTION_ATTEMPTS:
            row.state = CollectionJobState.SCHEDULED
            row.due_at = now + timedelta(minutes=10)
            row.completed_at = None
        else:
            row.state = CollectionJobState.FAILED
            row.completed_at = now
        row.error_code = payload.error_code or "COLLECTION_FAILED"
        row.error_message = payload.error_message or "指标采样失败"
        row.lease_id = None
        row.lease_expires_at = None
        row.heartbeat_at = None
        await session.commit()
        return row, row.state

    interactions = payload.likes + payload.comments + payload.shares + payload.saves
    engagement = Decimal(interactions) / Decimal(payload.views) if payload.views > 0 else None
    values = {
        "workspace_id": row.workspace_id,
        "publication_id": row.publication_id,
        "age_bucket": row.age_bucket,
        "captured_at": now,
        "views": payload.views,
        "likes": payload.likes,
        "comments": payload.comments,
        "shares": payload.shares,
        "saves": payload.saves,
        "followers_gained": payload.followers_gained,
        "watch_time_ms": payload.watch_time_ms,
        "completion_rate": None,
        "engagement_rate": engagement,
        "raw_metrics": payload.raw_metrics,
    }
    statement = pg_insert(PerformanceSnapshot).values(**values)
    statement = statement.on_conflict_do_update(
        constraint="performance_snapshot_unique",
        set_={
            key: value
            for key, value in values.items()
            if key not in {"workspace_id", "publication_id", "age_bucket"}
        },
    )
    await session.execute(statement)

    row.state = CollectionJobState.SUCCEEDED
    row.result_summary = {
        "views": payload.views,
        "likes": payload.likes,
        "comments": payload.comments,
        "shares": payload.shares,
        "saves": payload.saves,
    }
    row.error_code = None
    row.error_message = None
    row.completed_at = now
    row.lease_id = None
    row.lease_expires_at = None
    row.heartbeat_at = None
    await session.commit()
    return row, row.state


async def create_collection_job(
    session: AsyncSession, *, workspace_id: UUID, payload: CollectionJobCreateIn
) -> BrowserCollectionJob:
    publication = await session.scalar(
        select(Publication).where(
            Publication.workspace_id == workspace_id,
            Publication.id == payload.publication_id,
        )
    )
    if publication is None:
        raise ApiError(404, "PUBLICATION_NOT_FOUND", "发布记录不存在")
    if publication.platform != "WECHAT":
        raise ApiError(422, "COLLECTION_PLATFORM_UNSUPPORTED", "当前只支持公众号指标采样")
    account = await session.scalar(
        select(PlatformAccount).where(
            PlatformAccount.workspace_id == workspace_id,
            PlatformAccount.id == payload.platform_account_id,
            PlatformAccount.platform == "WECHAT",
        )
    )
    if account is None or account.status == "DISABLED":
        raise ApiError(422, "PLATFORM_ACCOUNT_NOT_ACTIVE", "采样账号不可用")
    device = await session.get(BrowserDevice, account.device_id)
    if device is None or device.status != BrowserDeviceStatus.ACTIVE:
        raise ApiError(422, "BROWSER_DEVICE_NOT_ACTIVE", "采样账号绑定的设备未激活")
    existing = await session.scalar(
        select(BrowserCollectionJob.id).where(
            BrowserCollectionJob.publication_id == publication.id,
            BrowserCollectionJob.collection_kind == CollectionKind.WECHAT_POST_METRICS,
            BrowserCollectionJob.age_bucket == payload.age_bucket,
        )
    )
    if existing is not None:
        raise ApiError(409, "COLLECTION_JOB_ALREADY_EXISTS", "该发布记录已存在相同时间桶的采样任务")
    job = await session.scalar(
        select(PublishJob)
        .where(PublishJob.publication_id == publication.id)
        .order_by(PublishJob.created_at.desc())
        .limit(1)
    )
    if job is not None and job.platform_account_id != account.id:
        raise ApiError(422, "PLATFORM_ACCOUNT_MISMATCH", "采样账号应使用该发布任务绑定的账号")
    row = BrowserCollectionJob(
        workspace_id=workspace_id,
        publication_id=publication.id,
        publish_job_id=job.id if job is not None else None,
        platform_account_id=account.id,
        device_id=account.device_id,
        platform="WECHAT",
        collection_kind=CollectionKind.WECHAT_POST_METRICS,
        age_bucket=payload.age_bucket,
        due_at=payload.due_at or datetime.now(UTC),
        state=CollectionJobState.SCHEDULED,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def list_collection_jobs(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    publication_id: UUID | None = None,
    publish_job_id: UUID | None = None,
    state: str | None = None,
    limit: int = 100,
) -> list[BrowserCollectionJob]:
    query = select(BrowserCollectionJob).where(BrowserCollectionJob.workspace_id == workspace_id)
    if publication_id is not None:
        query = query.where(BrowserCollectionJob.publication_id == publication_id)
    if publish_job_id is not None:
        query = query.where(BrowserCollectionJob.publish_job_id == publish_job_id)
    if state is not None:
        query = query.where(BrowserCollectionJob.state == state)
    return list(
        (
            await session.execute(query.order_by(BrowserCollectionJob.due_at.asc()).limit(limit))
        ).scalars()
    )


async def get_collection_job(
    session: AsyncSession, *, workspace_id: UUID, collection_id: UUID
) -> BrowserCollectionJob:
    row = await session.scalar(
        select(BrowserCollectionJob).where(
            BrowserCollectionJob.workspace_id == workspace_id,
            BrowserCollectionJob.id == collection_id,
        )
    )
    if row is None:
        raise ApiError(404, "COLLECTION_JOB_NOT_FOUND", "采样任务不存在")
    return row


async def update_collection_job(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    collection_id: UUID,
    payload: CollectionJobUpdateIn,
) -> BrowserCollectionJob:
    row = await session.scalar(
        select(BrowserCollectionJob)
        .where(
            BrowserCollectionJob.workspace_id == workspace_id,
            BrowserCollectionJob.id == collection_id,
        )
        .with_for_update()
    )
    if row is None:
        raise ApiError(404, "COLLECTION_JOB_NOT_FOUND", "采样任务不存在")
    if row.state == CollectionJobState.COLLECTING:
        raise ApiError(409, "COLLECTION_JOB_RUNNING", "采样任务正在执行，不能修改")
    fields = payload.model_fields_set
    if "due_at" in fields:
        if payload.due_at is None:
            raise ApiError(422, "COLLECTION_DUE_AT_REQUIRED", "due_at 不能设为 null")
        if row.state == CollectionJobState.SUCCEEDED:
            raise ApiError(409, "COLLECTION_JOB_COMPLETED", "已完成的采样任务不能再改期")
        row.due_at = payload.due_at
    if "state" in fields and payload.state is not None:
        if payload.state == "CANCELLED":
            if row.state == CollectionJobState.SUCCEEDED:
                raise ApiError(409, "COLLECTION_JOB_COMPLETED", "已完成的采样任务不能取消")
            row.state = CollectionJobState.CANCELLED
            row.completed_at = datetime.now(UTC)
            row.lease_id = None
            row.lease_expires_at = None
        elif payload.state == "SCHEDULED":
            if row.state == CollectionJobState.SUCCEEDED:
                raise ApiError(409, "COLLECTION_JOB_COMPLETED", "已完成的采样任务不能重新排期")
            row.state = CollectionJobState.SCHEDULED
            row.due_at = payload.due_at or row.due_at
            row.completed_at = None
            row.error_code = None
            row.error_message = None
            row.lease_id = None
            row.lease_expires_at = None
    await session.commit()
    await session.refresh(row)
    return row


async def delete_collection_job(
    session: AsyncSession, *, workspace_id: UUID, collection_id: UUID
) -> None:
    row = await session.scalar(
        select(BrowserCollectionJob)
        .where(
            BrowserCollectionJob.workspace_id == workspace_id,
            BrowserCollectionJob.id == collection_id,
        )
        .with_for_update()
    )
    if row is None:
        raise ApiError(404, "COLLECTION_JOB_NOT_FOUND", "采样任务不存在")
    if row.state == CollectionJobState.COLLECTING:
        raise ApiError(409, "COLLECTION_JOB_RUNNING", "采样任务正在执行，不能删除")
    await session.delete(row)
    await session.commit()


async def list_collection_jobs_for_job(
    session: AsyncSession, *, workspace_id: UUID, job_id: UUID
) -> list[BrowserCollectionJob]:
    job = await session.scalar(
        select(PublishJob).where(PublishJob.workspace_id == workspace_id, PublishJob.id == job_id)
    )
    if job is None:
        raise ApiError(404, "PUBLISH_JOB_NOT_FOUND", "发布任务不存在")
    rows = list(
        (
            await session.execute(
                select(BrowserCollectionJob)
                .where(
                    BrowserCollectionJob.workspace_id == workspace_id,
                    BrowserCollectionJob.publish_job_id == job_id,
                )
                .order_by(BrowserCollectionJob.due_at.asc())
            )
        ).scalars()
    )
    return rows


__all__ = [
    "COLLECTION_LEASE_SECONDS",
    "claim_next_collection",
    "complete_collection",
    "create_collection_job",
    "delete_collection_job",
    "get_collection_job",
    "heartbeat_collection",
    "list_collection_jobs_for_job",
    "mark_publish_job_published",
]

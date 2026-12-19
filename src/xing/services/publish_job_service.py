"""发布任务的创建、入队、租约领取与完成回写。"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.browser import (
    BrowserDevice,
    BrowserDeviceStatus,
    BrowserPlatform,
    PlatformAccount,
    PlatformAccountStatus,
    PublishAttempt,
    PublishAttemptStatus,
    PublishFailureCategory,
    PublishJob,
    PublishJobKind,
    PublishJobState,
    PublishOutcome,
    PublishSubmitPolicy,
)
from xing.models.content import Content, ContentVersion
from xing.schemas.browser_publishing import (
    ClaimedPublishJobOut,
    PlatformAccountOut,
    PublishJobCompleteIn,
    PublishJobCreateIn,
    PublishJobHeartbeatIn,
    PublishJobUpdateIn,
    PublishOutcomeName,
)
from xing.services.browser_device_service import BrowserDeviceContext

LEASE_SECONDS = 60
MAX_RESULT_BYTES = 32 * 1024
WECHAT_DRAFT_ADAPTER_VERSION = "p1.1.0"
_ALLOWED_PHASES = {
    "CLAIMED",
    "PREFLIGHT",
    "OPENING_EDITOR",
    "FILLING",
    "SAVING_DRAFT",
    "VERIFYING",
    "CLEANING_UP",
    "DONE",
}
_ACTIVE_ACCOUNT_STATES = (
    PublishJobState.APPROVED,
    PublishJobState.QUEUED,
    PublishJobState.PREPARING,
    PublishJobState.AWAITING_FINAL_CLICK,
)
_PLATFORM_SPECS: dict[str, tuple[str, int, int, str]] = {
    BrowserPlatform.WECHAT: (
        PublishJobKind.WECHAT_DRAFT,
        64,
        200_000,
        WECHAT_DRAFT_ADAPTER_VERSION,
    ),
    BrowserPlatform.XIAOHONGSHU: (PublishJobKind.XIAOHONGSHU_DRAFT, 20, 1_000, "p2.0.0"),
}
_DEFAULT_FAILURE_CATEGORY = {
    PublishOutcome.AUTH_REQUIRED: PublishFailureCategory.AUTH,
    PublishOutcome.LAYOUT_CHANGED: PublishFailureCategory.PLATFORM_LAYOUT,
    PublishOutcome.FAILED: PublishFailureCategory.TRANSIENT,
    PublishOutcome.NEEDS_REVIEW: PublishFailureCategory.AMBIGUOUS,
}
_SAFE_RETRY_CATEGORIES = {
    PublishFailureCategory.AUTH,
    PublishFailureCategory.PLATFORM_LAYOUT,
    PublishFailureCategory.TRANSIENT,
    PublishFailureCategory.DEVICE,
    PublishFailureCategory.CONFIG,
}


def _canonical_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


_UNSAFE_HTML_RE = re.compile(
    r"<\s*(script|iframe|object|embed|style|link|meta|form)\b|\son[a-z]+\s*=|(?:href|src)\s*=\s*[\"']?\s*javascript:",
    re.IGNORECASE,
)


def _validated_rich_html(value: str | None) -> str | None:
    if value is None:
        return None
    html = value.strip()
    if not html:
        return None
    if _UNSAFE_HTML_RE.search(html):
        raise ApiError(422, "PUBLISH_HTML_UNSAFE", "发布排版包含不支持的脚本或样式标签")
    return html


def _validate_phase(phase: str | None) -> str | None:
    if phase is None:
        return None
    normalized = phase.strip().upper()
    if normalized not in _ALLOWED_PHASES:
        raise ApiError(422, "INVALID_PUBLISH_PHASE", "未知的发布阶段")
    return normalized


async def create_publish_job(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    payload: PublishJobCreateIn,
) -> tuple[PublishJob, bool]:
    content = await session.get(Content, content_id)
    if content is None or content.workspace_id != workspace_id or content.deleted_at is not None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")
    if not content.current_version_number:
        raise ApiError(422, "CONTENT_EMPTY", "内容还没有版本，不能创建发布任务")

    account = await session.scalar(
        select(PlatformAccount).where(
            PlatformAccount.workspace_id == workspace_id,
            PlatformAccount.id == payload.platform_account_id,
        )
    )
    if account is None:
        raise ApiError(404, "PLATFORM_ACCOUNT_NOT_FOUND", "平台账号不存在")
    if account.status == PlatformAccountStatus.DISABLED:
        raise ApiError(422, "PLATFORM_ACCOUNT_DISABLED", "平台账号已停用")
    spec = _PLATFORM_SPECS.get(account.platform)
    if spec is None:
        raise ApiError(422, "PLATFORM_ADAPTER_NOT_IMPLEMENTED", "该平台尚未接入草稿 Adapter")
    job_kind, title_limit, body_limit, _adapter_version = spec
    device = await session.get(BrowserDevice, account.device_id)
    if device is None or device.status != BrowserDeviceStatus.ACTIVE:
        raise ApiError(
            422,
            "BROWSER_DEVICE_NOT_ACTIVE",
            "该平台账号绑定的设备已撤销或未激活，请在发布中心重新绑定当前设备",
        )

    version = await session.scalar(
        select(ContentVersion).where(
            ContentVersion.content_id == content_id,
            ContentVersion.version_number == content.current_version_number,
        )
    )
    title = (payload.title if payload.title is not None else content.title).strip()
    body = (payload.body if payload.body is not None else (version.body if version else "")).strip()
    if not title:
        raise ApiError(422, "PUBLISH_TITLE_EMPTY", "发布标题不能为空")
    if len(title) > title_limit:
        raise ApiError(
            422,
            "PUBLISH_TITLE_TOO_LONG",
            f"该平台标题最多 {title_limit} 个字符",
        )
    if not body:
        raise ApiError(422, "PUBLISH_BODY_EMPTY", "发布正文不能为空")
    if len(body) > body_limit:
        raise ApiError(422, "PUBLISH_BODY_TOO_LONG", f"该平台正文最多 {body_limit} 个字符")

    rich_html = _validated_rich_html(payload.html)
    job_payload: dict[str, Any] = {"title": title, "body": body}
    if rich_html:
        job_payload["html"] = rich_html
    payload_hash = _canonical_hash({"title": title, "body": body})
    idempotency_key = (
        payload.idempotency_key.strip()
        if payload.idempotency_key
        else f"{content_id}:v{content.current_version_number}:{account.id}:{payload_hash[:32]}"
    )
    existing = await session.scalar(
        select(PublishJob).where(
            PublishJob.workspace_id == workspace_id,
            PublishJob.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        # 显式幂等键永远复用；服务端默认键只复用未取消的历史任务。
        # 否则用户取消一次失败任务后，将永远无法为同一内容重新创建发布任务。
        if payload.idempotency_key or existing.state != PublishJobState.CANCELLED:
            return existing, False
        idempotency_key = f"{idempotency_key}:re:{uuid4().hex[:8]}"
    active_same = await session.scalar(
        select(PublishJob).where(
            PublishJob.platform_account_id == account.id,
            PublishJob.payload_hash == payload_hash,
            PublishJob.state.in_(_ACTIVE_ACCOUNT_STATES),
        )
    )
    if active_same is not None:
        return active_same, False

    job = PublishJob(
        workspace_id=workspace_id,
        content_id=content_id,
        content_version_number=content.current_version_number,
        platform_account_id=account.id,
        device_id=account.device_id,
        platform=account.platform,
        job_kind=job_kind,
        state=PublishJobState.DRAFT,
        payload=job_payload,
        payload_hash=payload_hash,
        idempotency_key=idempotency_key,
        submit_policy=PublishSubmitPolicy.MANUAL_FINAL,
        max_attempts=3,
        created_by=user_id,
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return job, True


async def list_publish_jobs(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID | None = None,
    state: str | None = None,
    limit: int = 50,
) -> list[PublishJob]:
    query = select(PublishJob).where(PublishJob.workspace_id == workspace_id)
    if content_id is not None:
        query = query.where(PublishJob.content_id == content_id)
    if state is not None:
        query = query.where(PublishJob.state == state)
    return list(
        (
            await session.execute(
                query.order_by(PublishJob.created_at.desc(), PublishJob.id.desc()).limit(limit)
            )
        ).scalars()
    )


async def get_publish_job_detail(
    session: AsyncSession, *, workspace_id: UUID, job_id: UUID
) -> tuple[PublishJob, list[PublishAttempt]]:
    job = await session.scalar(
        select(PublishJob).where(PublishJob.workspace_id == workspace_id, PublishJob.id == job_id)
    )
    if job is None:
        raise ApiError(404, "PUBLISH_JOB_NOT_FOUND", "发布任务不存在")
    attempts = list(
        (
            await session.execute(
                select(PublishAttempt)
                .where(PublishAttempt.job_id == job.id)
                .order_by(PublishAttempt.attempt_number.desc())
            )
        ).scalars()
    )
    return job, attempts


async def approve_publish_job(
    session: AsyncSession, *, workspace_id: UUID, job_id: UUID, user_id: UUID
) -> PublishJob:
    job = await session.scalar(
        select(PublishJob)
        .where(PublishJob.workspace_id == workspace_id, PublishJob.id == job_id)
        .with_for_update()
    )
    if job is None:
        raise ApiError(404, "PUBLISH_JOB_NOT_FOUND", "发布任务不存在")
    if job.state == PublishJobState.APPROVED:
        return job
    if job.state != PublishJobState.DRAFT:
        raise ApiError(409, "PUBLISH_JOB_NOT_APPROVABLE", f"当前状态 {job.state} 不能审批")
    active_id = await session.scalar(
        select(PublishJob.id).where(
            PublishJob.platform_account_id == job.platform_account_id,
            PublishJob.id != job.id,
            PublishJob.state.in_(_ACTIVE_ACCOUNT_STATES),
        )
    )
    if active_id is not None:
        raise ApiError(409, "PLATFORM_ACCOUNT_BUSY", "该平台账号已有待执行或待确认的任务")
    job.state = PublishJobState.APPROVED
    job.approved_at = datetime.now(UTC)
    job.approved_by = user_id
    await session.commit()
    await session.refresh(job)
    return job


async def enqueue_publish_job(
    session: AsyncSession, *, workspace_id: UUID, job_id: UUID
) -> PublishJob:
    job = await session.scalar(
        select(PublishJob)
        .where(PublishJob.workspace_id == workspace_id, PublishJob.id == job_id)
        .with_for_update()
    )
    if job is None:
        raise ApiError(404, "PUBLISH_JOB_NOT_FOUND", "发布任务不存在")
    if job.state == PublishJobState.QUEUED:
        return job
    if job.state == PublishJobState.DRAFT:
        raise ApiError(409, "PUBLISH_JOB_NEEDS_APPROVAL", "任务需要先完成内容审批")
    retrying = job.state in {
        PublishJobState.FAILED,
        PublishJobState.AUTH_REQUIRED,
        PublishJobState.LAYOUT_CHANGED,
    }
    if job.state != PublishJobState.APPROVED and not retrying:
        raise ApiError(409, "PUBLISH_JOB_NOT_ENQUEUEABLE", f"当前状态 {job.state} 不能入队")
    attempt_count = (
        await session.scalar(
            select(func.count()).select_from(PublishAttempt).where(PublishAttempt.job_id == job.id)
        )
        or 0
    )
    if retrying:
        if not job.retryable or attempt_count >= job.max_attempts:
            raise ApiError(
                409, "PUBLISH_JOB_RETRY_NOT_SAFE", "失败结果可能已产生平台副作用，或已达到重试上限"
            )
    elif attempt_count >= job.max_attempts:
        raise ApiError(409, "PUBLISH_JOB_MAX_ATTEMPTS", "已达到该任务的最大执行次数")

    active_id = await session.scalar(
        select(PublishJob.id).where(
            PublishJob.platform_account_id == job.platform_account_id,
            PublishJob.id != job.id,
            PublishJob.state.in_(_ACTIVE_ACCOUNT_STATES),
        )
    )
    if active_id is not None:
        raise ApiError(409, "PLATFORM_ACCOUNT_BUSY", "该平台账号已有进行中的发布任务")

    job.state = PublishJobState.QUEUED
    job.enqueued_at = datetime.now(UTC)
    job.error_code = None
    job.error_message = None
    job.failure_category = None
    job.retryable = False
    job.finished_at = None
    await session.commit()
    await session.refresh(job)
    return job


async def requeue_publish_job_after_review(
    session: AsyncSession, *, workspace_id: UUID, job_id: UUID
) -> PublishJob:
    job = await session.scalar(
        select(PublishJob)
        .where(PublishJob.workspace_id == workspace_id, PublishJob.id == job_id)
        .with_for_update()
    )
    if job is None:
        raise ApiError(404, "PUBLISH_JOB_NOT_FOUND", "发布任务不存在")
    if job.state != PublishJobState.NEEDS_REVIEW:
        raise ApiError(409, "PUBLISH_JOB_NOT_IN_REVIEW", "只有人工检查状态的任务可以确认重试")
    attempt_count = (
        await session.scalar(
            select(func.count()).select_from(PublishAttempt).where(PublishAttempt.job_id == job.id)
        )
        or 0
    )
    if attempt_count >= job.max_attempts:
        raise ApiError(409, "PUBLISH_JOB_MAX_ATTEMPTS", "任务已达到最大执行次数")
    active_id = await session.scalar(
        select(PublishJob.id).where(
            PublishJob.platform_account_id == job.platform_account_id,
            PublishJob.id != job.id,
            PublishJob.state.in_(_ACTIVE_ACCOUNT_STATES),
        )
    )
    if active_id is not None:
        raise ApiError(409, "PLATFORM_ACCOUNT_BUSY", "该平台账号已有进行中的发布任务")
    job.state = PublishJobState.QUEUED
    job.enqueued_at = datetime.now(UTC)
    job.error_code = None
    job.error_message = None
    job.failure_category = None
    job.retryable = False
    job.finished_at = None
    await session.commit()
    await session.refresh(job)
    return job


async def update_publish_job(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    job_id: UUID,
    payload: PublishJobUpdateIn,
) -> PublishJob:
    job = await session.scalar(
        select(PublishJob)
        .where(PublishJob.workspace_id == workspace_id, PublishJob.id == job_id)
        .with_for_update()
    )
    if job is None:
        raise ApiError(404, "PUBLISH_JOB_NOT_FOUND", "发布任务不存在")
    if job.state != PublishJobState.DRAFT:
        raise ApiError(
            409, "PUBLISH_JOB_NOT_EDITABLE", "只有待审核任务可以修改；已审批任务需重新创建"
        )

    fields = payload.model_fields_set
    account = await session.get(PlatformAccount, job.platform_account_id)
    if "platform_account_id" in fields:
        if payload.platform_account_id is None or account is None:
            raise ApiError(422, "PLATFORM_ACCOUNT_REQUIRED", "必须选择平台账号")
        account = await session.scalar(
            select(PlatformAccount).where(
                PlatformAccount.workspace_id == workspace_id,
                PlatformAccount.id == payload.platform_account_id,
            )
        )
        if account is None:
            raise ApiError(404, "PLATFORM_ACCOUNT_NOT_FOUND", "平台账号不存在")
        if account.status == PlatformAccountStatus.DISABLED:
            raise ApiError(422, "PLATFORM_ACCOUNT_DISABLED", "平台账号已停用")
        device = await session.get(BrowserDevice, account.device_id)
        if device is None or device.status != BrowserDeviceStatus.ACTIVE:
            raise ApiError(422, "BROWSER_DEVICE_NOT_ACTIVE", "平台账号绑定的设备不可用")
        spec = _PLATFORM_SPECS.get(account.platform)
        if spec is None:
            raise ApiError(422, "PLATFORM_ADAPTER_NOT_IMPLEMENTED", "该平台尚未接入草稿 Adapter")
        job.platform_account_id = account.id
        job.device_id = account.device_id
        job.platform = account.platform
        job.job_kind = spec[0]
    assert account is not None
    spec = _PLATFORM_SPECS.get(job.platform)
    if spec is None:
        raise ApiError(422, "PLATFORM_ADAPTER_NOT_IMPLEMENTED", "该平台尚未接入草稿 Adapter")
    _kind, title_limit, body_limit, _adapter_version = spec
    title = str(job.payload.get("title") or "")
    body = str(job.payload.get("body") or "")
    if "title" in fields:
        if payload.title is None or not payload.title.strip():
            raise ApiError(422, "PUBLISH_TITLE_EMPTY", "发布标题不能为空")
        title = payload.title.strip()
    if "body" in fields:
        if payload.body is None or not payload.body.strip():
            raise ApiError(422, "PUBLISH_BODY_EMPTY", "发布正文不能为空")
        body = payload.body.strip()
    if len(title) > title_limit:
        raise ApiError(422, "PUBLISH_TITLE_TOO_LONG", f"该平台标题最多 {title_limit} 个字符")
    if len(body) > body_limit:
        raise ApiError(422, "PUBLISH_BODY_TOO_LONG", f"该平台正文最多 {body_limit} 个字符")
    html_provided = "html" in fields
    rich_html = _validated_rich_html(payload.html) if html_provided else None
    content_changed = any(key in fields for key in ("title", "body", "platform_account_id"))
    existing_html = job.payload.get("html") if isinstance(job.payload, dict) else None
    new_payload: dict[str, Any] = {"title": title, "body": body}
    if html_provided:
        if rich_html:
            new_payload["html"] = rich_html
    elif not content_changed and isinstance(existing_html, str) and existing_html.strip():
        # 仅调整重试次数/计划时间时保留已生成的排版快照。
        new_payload["html"] = existing_html
    new_hash = _canonical_hash({"title": title, "body": body})
    active_same = await session.scalar(
        select(PublishJob.id).where(
            PublishJob.platform_account_id == job.platform_account_id,
            PublishJob.payload_hash == new_hash,
            PublishJob.id != job.id,
            PublishJob.state.in_(_ACTIVE_ACCOUNT_STATES),
        )
    )
    if active_same is not None:
        raise ApiError(409, "DUPLICATE_ACTIVE_PUBLISH_JOB", "该账号已有相同内容的活动发布任务")
    job.payload = new_payload
    job.payload_hash = new_hash
    if "max_attempts" in fields and payload.max_attempts is not None:
        job.max_attempts = payload.max_attempts
    if "scheduled_at" in fields:
        job.scheduled_at = payload.scheduled_at
    await session.commit()
    await session.refresh(job)
    return job


async def delete_publish_job(session: AsyncSession, *, workspace_id: UUID, job_id: UUID) -> None:
    job = await session.scalar(
        select(PublishJob)
        .where(PublishJob.workspace_id == workspace_id, PublishJob.id == job_id)
        .with_for_update()
    )
    if job is None:
        raise ApiError(404, "PUBLISH_JOB_NOT_FOUND", "发布任务不存在")
    if job.state not in {
        PublishJobState.DRAFT,
        PublishJobState.CANCELLED,
        PublishJobState.FAILED,
        PublishJobState.AUTH_REQUIRED,
        PublishJobState.LAYOUT_CHANGED,
        PublishJobState.NEEDS_REVIEW,
    }:
        raise ApiError(409, "PUBLISH_JOB_NOT_DELETABLE", "运行中、待人工发布或已发布的任务不能删除")
    await session.delete(job)
    await session.commit()


async def cancel_publish_job(
    session: AsyncSession, *, workspace_id: UUID, job_id: UUID
) -> PublishJob:
    job = await session.scalar(
        select(PublishJob)
        .where(PublishJob.workspace_id == workspace_id, PublishJob.id == job_id)
        .with_for_update()
    )
    if job is None:
        raise ApiError(404, "PUBLISH_JOB_NOT_FOUND", "发布任务不存在")
    if job.state == PublishJobState.PREPARING:
        raise ApiError(409, "PUBLISH_JOB_RUNNING", "任务正在本机执行，不能直接取消")
    if job.state != PublishJobState.CANCELLED:
        job.state = PublishJobState.CANCELLED
        job.finished_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(job)
    return job


async def _reclaim_expired_attempts(session: AsyncSession, device_id: UUID) -> None:
    now = datetime.now(UTC)
    attempts = list(
        (
            await session.execute(
                select(PublishAttempt)
                .where(
                    PublishAttempt.device_id == device_id,
                    PublishAttempt.status.in_(
                        (PublishAttemptStatus.LEASED, PublishAttemptStatus.RUNNING)
                    ),
                    PublishAttempt.lease_expires_at < now,
                )
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for attempt in attempts:
        attempt.status = PublishAttemptStatus.EXPIRED
        attempt.finished_at = now
        attempt.error = {
            **(attempt.error or {}),
            "code": "LEASE_EXPIRED",
            "message": "设备租约过期；为避免重复草稿，任务转为人工检查。",
        }
        job = await session.get(PublishJob, attempt.job_id)
        if job is not None and job.state == PublishJobState.PREPARING:
            job.state = PublishJobState.NEEDS_REVIEW
            job.error_code = "LEASE_EXPIRED"
            job.error_message = "设备租约过期，任务可能已部分执行，请人工检查平台草稿。"
            job.failure_category = PublishFailureCategory.AMBIGUOUS
            job.retryable = False
            job.finished_at = now


async def claim_next_publish_job(
    session: AsyncSession, device: BrowserDeviceContext
) -> ClaimedPublishJobOut | None:
    await _reclaim_expired_attempts(session, device.device_id)

    job = await session.scalar(
        select(PublishJob)
        .where(
            PublishJob.device_id == device.device_id,
            PublishJob.state == PublishJobState.QUEUED,
        )
        .order_by(PublishJob.created_at.asc(), PublishJob.id.asc())
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if job is None:
        await session.commit()
        return None

    account = await session.get(PlatformAccount, job.platform_account_id)
    if account is None or account.device_id != device.device_id:
        await session.commit()
        raise ApiError(409, "PLATFORM_ACCOUNT_MISMATCH", "任务绑定的平台账号与设备不一致")

    max_attempt = await session.scalar(
        select(func.max(PublishAttempt.attempt_number)).where(PublishAttempt.job_id == job.id)
    )
    next_attempt_number = (max_attempt or 0) + 1
    if next_attempt_number > job.max_attempts:
        job.state = PublishJobState.FAILED
        job.error_code = "PUBLISH_JOB_MAX_ATTEMPTS"
        job.error_message = "任务已达到最大执行次数"
        job.retryable = False
        job.finished_at = datetime.now(UTC)
        await session.commit()
        return None
    max_fencing = await session.scalar(
        select(func.max(PublishAttempt.fencing_token)).where(PublishAttempt.job_id == job.id)
    )
    now = datetime.now(UTC)
    attempt = PublishAttempt(
        workspace_id=job.workspace_id,
        job_id=job.id,
        device_id=device.device_id,
        attempt_number=next_attempt_number,
        status=PublishAttemptStatus.LEASED,
        lease_id=uuid4(),
        fencing_token=(max_fencing or 0) + 1,
        lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
        heartbeat_at=now,
        phase="CLAIMED",
    )
    session.add(attempt)
    job.state = PublishJobState.PREPARING
    job.error_code = None
    job.error_message = None
    await session.commit()
    await session.refresh(attempt)

    return ClaimedPublishJobOut(
        id=job.id,
        workspace_id=job.workspace_id,
        job_kind=job.job_kind,
        platform=job.platform,
        payload=job.payload,
        lease_id=attempt.lease_id,
        fencing_token=attempt.fencing_token,
        lease_expires_at=attempt.lease_expires_at,
        adapter_version=_PLATFORM_SPECS[job.platform][3],
        account=PlatformAccountOut.model_validate(account),
    )


async def _locked_active_attempt(
    session: AsyncSession,
    *,
    device: BrowserDeviceContext,
    job_id: UUID,
    lease_id: UUID,
    fencing_token: int,
) -> PublishAttempt:
    now = datetime.now(UTC)
    attempt = await session.scalar(
        select(PublishAttempt)
        .where(
            PublishAttempt.job_id == job_id,
            PublishAttempt.device_id == device.device_id,
            PublishAttempt.lease_id == lease_id,
            PublishAttempt.fencing_token == fencing_token,
            PublishAttempt.status.in_((PublishAttemptStatus.LEASED, PublishAttemptStatus.RUNNING)),
            PublishAttempt.lease_expires_at > now,
        )
        .with_for_update()
    )
    if attempt is None:
        raise ApiError(409, "PUBLISH_LEASE_LOST", "发布任务租约已失效，本次结果不会被接受")
    return attempt


async def heartbeat_publish_job(
    session: AsyncSession,
    device: BrowserDeviceContext,
    *,
    job_id: UUID,
    payload: PublishJobHeartbeatIn,
) -> datetime:
    attempt = await _locked_active_attempt(
        session,
        device=device,
        job_id=job_id,
        lease_id=payload.lease_id,
        fencing_token=payload.fencing_token,
    )
    now = datetime.now(UTC)
    attempt.status = PublishAttemptStatus.RUNNING
    attempt.phase = _validate_phase(payload.phase) or attempt.phase
    if payload.message is not None:
        attempt.message = payload.message
    attempt.heartbeat_at = now
    attempt.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
    await session.commit()
    return attempt.lease_expires_at


async def complete_publish_job(
    session: AsyncSession,
    device: BrowserDeviceContext,
    *,
    job_id: UUID,
    payload: PublishJobCompleteIn,
) -> tuple[PublishJob, PublishOutcomeName]:
    result_bytes = json.dumps(payload.result, ensure_ascii=False).encode("utf-8")
    if len(result_bytes) > MAX_RESULT_BYTES:
        raise ApiError(422, "PUBLISH_RESULT_TOO_LARGE", "Worker 返回的结果过大")

    attempt = await _locked_active_attempt(
        session,
        device=device,
        job_id=job_id,
        lease_id=payload.lease_id,
        fencing_token=payload.fencing_token,
    )
    job = await session.scalar(select(PublishJob).where(PublishJob.id == job_id).with_for_update())
    if job is None:
        raise ApiError(404, "PUBLISH_JOB_NOT_FOUND", "发布任务不存在")

    now = datetime.now(UTC)
    outcome = payload.outcome
    state_map = {
        PublishOutcome.PREPARED: PublishJobState.AWAITING_FINAL_CLICK,
        PublishOutcome.AUTH_REQUIRED: PublishJobState.AUTH_REQUIRED,
        PublishOutcome.LAYOUT_CHANGED: PublishJobState.LAYOUT_CHANGED,
        PublishOutcome.FAILED: PublishJobState.FAILED,
        PublishOutcome.NEEDS_REVIEW: PublishJobState.NEEDS_REVIEW,
    }
    attempt.adapter_version = payload.adapter_version
    attempt.outcome = outcome
    attempt.result = payload.result
    attempt.phase = "DONE"
    attempt.message = None
    attempt.finished_at = now
    attempt.status = (
        PublishAttemptStatus.SUCCEEDED
        if outcome == PublishOutcome.PREPARED
        else PublishAttemptStatus.FAILED
    )
    failure_category = (
        None
        if outcome == PublishOutcome.PREPARED
        else (payload.failure_category or _DEFAULT_FAILURE_CATEGORY[outcome])
    )
    can_retry = (
        outcome != PublishOutcome.PREPARED
        and outcome != PublishOutcome.NEEDS_REVIEW
        and not payload.mutation_started
        and attempt.attempt_number < job.max_attempts
        and failure_category in _SAFE_RETRY_CATEGORIES
    )
    attempt.failure_category = failure_category
    attempt.mutation_started = payload.mutation_started
    attempt.retryable = can_retry
    if outcome != PublishOutcome.PREPARED:
        attempt.error = {
            "code": payload.error_code or outcome,
            "message": payload.error_message or "",
            "failure_category": failure_category,
        }

    job.state = state_map[outcome]
    job.failure_category = failure_category
    job.retryable = can_retry
    job.error_code = None if outcome == PublishOutcome.PREPARED else (payload.error_code or outcome)
    job.error_message = None if outcome == PublishOutcome.PREPARED else payload.error_message
    if outcome == PublishOutcome.PREPARED:
        job.prepared_at = now
        job.finished_at = None
    else:
        job.finished_at = now

    account = await session.get(PlatformAccount, job.platform_account_id)
    if account is not None:
        account.last_checked_at = now
        if outcome == PublishOutcome.PREPARED:
            account.status = PlatformAccountStatus.READY
        elif outcome == PublishOutcome.AUTH_REQUIRED:
            account.status = PlatformAccountStatus.AUTH_REQUIRED
        elif outcome == PublishOutcome.LAYOUT_CHANGED:
            account.status = PlatformAccountStatus.LAYOUT_CHANGED

    await session.commit()
    await session.refresh(job)
    return job, outcome


__all__ = [
    "LEASE_SECONDS",
    "approve_publish_job",
    "cancel_publish_job",
    "claim_next_publish_job",
    "complete_publish_job",
    "create_publish_job",
    "delete_publish_job",
    "enqueue_publish_job",
    "get_publish_job_detail",
    "heartbeat_publish_job",
    "list_publish_jobs",
    "requeue_publish_job_after_review",
    "update_publish_job",
]

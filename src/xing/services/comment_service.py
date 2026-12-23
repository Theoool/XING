"""评论采集 service：入队、browser-agent 协议（claim / heartbeat / complete）、读接口。

平台差异全部留在 browser-worker 的 adapter 里（它回传归一化后的 ``CommentItem``）。
这里负责：能力闸门（`supports_comments`）、lease + fencing、评论 upsert（唯一键去重）、
续页（BACKFILL）以及失败回写。协议与 ``author_service`` 同构。

纯逻辑（不碰库的东西）目前没有——评论采集的规则都在这一层。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.core.errors import ApiError
from xing.db.transaction import commit_phase
from xing.models.author import AuthorWork, TrackedAuthor
from xing.models.browser import PlatformAccount, PlatformAccountStatus
from xing.models.comment import (
    CommentSyncJob,
    CommentSyncJobState,
    CommentSyncReason,
    WorkComment,
)
from xing.schemas.browser_publishing import PlatformAccountOut
from xing.schemas.comment import (
    AuthorCommentSyncOut,
    ClaimedCommentSyncJobOut,
    CommentItem,
    CommentSyncCompleteIn,
    CommentSyncHeartbeatIn,
    WorkCommentOut,
)
from xing.services.browser_device_service import BrowserDeviceContext
from xing.sources.registry import get_capability

#: 一个采集任务最多被领取几次（租约过期 / 失败重试的上限）。
MAX_SYNC_ATTEMPTS = 3
#: 单次「给作者排评论采集」最多看多少条作品。
DEFAULT_AUTHOR_WORK_LIMIT = 5
MAX_AUTHOR_WORK_LIMIT = 20
#: tracked_authors.platform → platform_accounts.platform（大写枚举），与 author_service 一致。
_ACCOUNT_PLATFORM = {"douyin": "DOUYIN", "wechat_mp": "WECHAT"}
_OPEN_JOB_STATES = (CommentSyncJobState.SCHEDULED, CommentSyncJobState.COLLECTING)
#: 评论正文长度上限，与迁移 0112 的 CHECK 对齐。
MAX_COMMENT_CHARS = 2000

log = structlog.get_logger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def _is_auth_error(code: str) -> bool:
    """adapter 抛的 WorkerError code 形如 ``DOUYIN_AUTH_REQUIRED``；两种写法都认。"""
    return code == "AUTH_REQUIRED" or code.endswith("_AUTH_REQUIRED")


def _is_layout_error(code: str) -> bool:
    return code == "LAYOUT_CHANGED" or code.endswith("_LAYOUT_CHANGED")


# --------------------------------------------------------------------------- 能力闸门


def _ensure_comment_capable(platform: str) -> None:
    cap = get_capability(platform)
    if cap is None or not cap.supports_comments:
        raise ApiError(
            422,
            "COMMENT_COLLECTION_UNSUPPORTED",
            f"该平台暂不支持评论采集：{platform}",
        )


# --------------------------------------------------------------------------- 入队


async def _resolve_sync_account(
    session: AsyncSession, *, platform: str, workspace_id: UUID
) -> PlatformAccount | None:
    """该 workspace 下同平台的第一个 platform account（优先 READY）。"""
    account_platform = _ACCOUNT_PLATFORM.get(platform)
    if account_platform is None:
        return None
    return await session.scalar(
        select(PlatformAccount)
        .where(
            PlatformAccount.workspace_id == workspace_id,
            PlatformAccount.platform == account_platform,
        )
        .order_by((PlatformAccount.status == "READY").desc(), PlatformAccount.created_at.asc())
        .limit(1)
    )


async def _has_open_job(session: AsyncSession, work_id: UUID) -> bool:
    found = await session.scalar(
        select(CommentSyncJob.id)
        .where(CommentSyncJob.work_id == work_id, CommentSyncJob.state.in_(_OPEN_JOB_STATES))
        .limit(1)
    )
    return found is not None


async def enqueue_comment_sync(
    session: AsyncSession,
    *,
    work: AuthorWork,
    reason: str = CommentSyncReason.MANUAL,
    page_limit: int = 1,
    cursor: str | None = None,
    account: PlatformAccount | None = None,
) -> CommentSyncJob | None:
    """给一条作品排一个评论采集任务。

    同一作品同时只允许一个未完成任务（partial unique index）；已有未完成 / 平台不支持 /
    没有可用的 platform account 时返回 None（不报错）。

    ``account`` 省略时按「同平台第一个账号（优先 READY）」解析；作者同步完成后的
    自动排队会传入当时那台设备上的账号 —— 它的 ``device_id`` 正好等于 browser-agent
    会话里的 ``app.browser_device_id``，RLS 的 agent 通道才过得去。
    """
    cap = get_capability(work.platform)
    if cap is None or not cap.supports_comments:
        return None
    if await _has_open_job(session, work.id):
        return None
    if account is None:
        account = await _resolve_sync_account(
            session, platform=work.platform, workspace_id=work.workspace_id
        )
    if account is None:
        return None
    job = CommentSyncJob(
        workspace_id=work.workspace_id,
        work_id=work.id,
        author_id=work.author_id,
        platform_account_id=account.id,
        device_id=account.device_id,
        platform=work.platform,
        state=CommentSyncJobState.SCHEDULED,
        reason=reason,
        page_limit=max(1, min(page_limit, 20)),
        cursor=cursor,
    )
    # 并发下唯一部分索引可能撞车（同一作品只允许一个未完成任务）→ 用 savepoint
    # 兜住这一条 INSERT，撞了就当作「已有任务」返回 None，不污染外层事务。
    try:
        async with session.begin_nested():
            session.add(job)
            await session.flush()
    except IntegrityError:
        return None
    await session.refresh(job)
    return job


async def enqueue_author_comment_sync(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    author_id: UUID,
    limit: int = DEFAULT_AUTHOR_WORK_LIMIT,
) -> AuthorCommentSyncOut:
    """打开一个账号的评论采集，并给它最近的作品各排一个采集任务。

    ``collect_comments`` 从这一刻起为 true —— 之后该账号的新作品也会被排上
    （由调度入口按需调用 ``enqueue_comment_sync``）。
    """
    author = await session.scalar(
        select(TrackedAuthor).where(
            TrackedAuthor.id == author_id, TrackedAuthor.workspace_id == workspace_id
        )
    )
    if author is None:
        raise ApiError(404, "AUTHOR_NOT_FOUND", "追踪的作者不存在")
    _ensure_comment_capable(author.platform)

    n = max(1, min(limit, MAX_AUTHOR_WORK_LIMIT))
    works = list(
        (
            await session.execute(
                select(AuthorWork)
                .where(AuthorWork.author_id == author.id)
                .order_by(
                    AuthorWork.published_at.desc().nullslast(),
                    AuthorWork.created_at.desc(),
                )
                .limit(n)
            )
        ).scalars()
    )
    author.collect_comments = True
    author.updated_at = _now()
    queued = 0
    for work in works:
        job = await enqueue_comment_sync(session, work=work)
        if job is not None:
            queued += 1
    await session.flush()
    return AuthorCommentSyncOut(
        author_id=author.id, collect_comments=True, queued=queued, considered=len(works)
    )


#: collect_comments 开时，单次作者同步最多自动排几条作品的评论采集。
AUTO_COMMENT_MAX_PER_SYNC = 3


async def enqueue_comment_sync_for_new_works(
    session: AsyncSession, *, works: list[AuthorWork], account: PlatformAccount
) -> int:
    """作者同步带来新作品后自动排评论采集（最多 ``AUTO_COMMENT_MAX_PER_SYNC`` 条）。

    ``account`` 用本次同步任务自己的账号 —— 它的 ``device_id`` 就是 browser-agent
    会话里的 ``app.browser_device_id``，agent 那条 RLS 通道才过得去。
    """
    queued = 0
    for work in works[:AUTO_COMMENT_MAX_PER_SYNC]:
        if await enqueue_comment_sync(session, work=work, account=account) is not None:
            queued += 1
    return queued


# --------------------------------------------------------------------------- browser-agent 协议


async def _reclaim_expired_comment_sync(session: AsyncSession, device_id: UUID) -> None:
    now = _now()
    rows = list(
        (
            await session.execute(
                select(CommentSyncJob)
                .where(
                    CommentSyncJob.device_id == device_id,
                    CommentSyncJob.state == CommentSyncJobState.COLLECTING,
                    CommentSyncJob.lease_expires_at.is_not(None),
                    CommentSyncJob.lease_expires_at < now,
                )
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for row in rows:
        row.lease_id = None
        row.lease_expires_at = None
        row.heartbeat_at = None
        if row.attempt_count < MAX_SYNC_ATTEMPTS:
            row.state = CommentSyncJobState.SCHEDULED
            row.error_code = "COMMENT_SYNC_LEASE_EXPIRED"
            row.error_message = "评论采集租约过期，稍后重试"
        else:
            row.state = CommentSyncJobState.FAILED
            row.completed_at = now
            row.error_code = "COMMENT_SYNC_LEASE_EXPIRED"
            row.error_message = "评论采集多次超时，已停止重试"


async def claim_next_comment_sync(
    session: AsyncSession, device: BrowserDeviceContext
) -> ClaimedCommentSyncJobOut | None:
    await _reclaim_expired_comment_sync(session, device.device_id)
    now = _now()
    row = await session.scalar(
        select(CommentSyncJob)
        .where(
            CommentSyncJob.device_id == device.device_id,
            CommentSyncJob.state == CommentSyncJobState.SCHEDULED,
        )
        .order_by(CommentSyncJob.created_at.asc(), CommentSyncJob.id.asc())
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if row is None:
        await session.flush()
        return None

    work = await session.get(AuthorWork, row.work_id)
    account = await session.get(PlatformAccount, row.platform_account_id)
    if work is None or account is None or account.device_id != device.device_id:
        await session.flush()
        raise ApiError(409, "COMMENT_SYNC_TARGET_MISMATCH", "评论采集目标与设备不一致")

    lease_id = uuid4()
    row.state = CommentSyncJobState.COLLECTING
    row.lease_id = lease_id
    row.fencing_token = row.attempt_count + 1
    row.attempt_count += 1
    row.lease_expires_at = now + timedelta(seconds=settings.author_sync_lease_seconds)
    row.heartbeat_at = now
    row.error_code = None
    row.error_message = None
    await session.flush()
    await session.refresh(row)

    return ClaimedCommentSyncJobOut(
        id=row.id,
        workspace_id=row.workspace_id,
        work_id=row.work_id,
        author_id=row.author_id,
        platform=row.platform,
        platform_work_id=work.platform_work_id,
        work_url=work.url,
        page_limit=row.page_limit,
        cursor=row.cursor,
        lease_id=lease_id,
        fencing_token=row.fencing_token,
        lease_expires_at=row.lease_expires_at,
        account=PlatformAccountOut.model_validate(account),
    )


async def _locked_comment_sync(
    session: AsyncSession,
    *,
    device: BrowserDeviceContext,
    job_id: UUID,
    lease_id: UUID,
    fencing_token: int,
) -> CommentSyncJob:
    now = _now()
    row = await session.scalar(
        select(CommentSyncJob)
        .where(
            CommentSyncJob.id == job_id,
            CommentSyncJob.device_id == device.device_id,
            CommentSyncJob.state == CommentSyncJobState.COLLECTING,
            CommentSyncJob.lease_id == lease_id,
            CommentSyncJob.fencing_token == fencing_token,
            CommentSyncJob.lease_expires_at > now,
        )
        .with_for_update()
    )
    if row is None:
        raise ApiError(409, "COMMENT_SYNC_LEASE_LOST", "评论采集任务租约已失效")
    return row


async def heartbeat_comment_sync(
    session: AsyncSession,
    device: BrowserDeviceContext,
    *,
    job_id: UUID,
    payload: CommentSyncHeartbeatIn,
) -> datetime:
    row = await _locked_comment_sync(
        session,
        device=device,
        job_id=job_id,
        lease_id=payload.lease_id,
        fencing_token=payload.fencing_token,
    )
    now = _now()
    row.lease_expires_at = now + timedelta(seconds=settings.author_sync_lease_seconds)
    row.heartbeat_at = now
    await session.flush()
    return row.lease_expires_at


async def _upsert_comments(
    session: AsyncSession, *, work: AuthorWork, items: list[CommentItem], now: datetime
) -> int:
    """把一页评论写进 ``work_comments``（唯一键 upsert），返回写入条数。"""
    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    for item in items:
        comment_id = item.comment_id.strip()
        text_value = (item.text or "").strip()[:MAX_COMMENT_CHARS]
        if not comment_id or not text_value or comment_id in seen:
            continue
        seen.add(comment_id)
        rows.append(
            {
                "workspace_id": work.workspace_id,
                "work_id": work.id,
                "author_id": work.author_id,
                "platform": work.platform,
                "platform_comment_id": comment_id,
                "parent_comment_id": (item.parent_comment_id or "").strip() or None,
                "text": text_value,
                "like_count": item.like_count,
                "reply_count": item.reply_count,
                "published_at": item.published_at,
                "author_key": (item.author_key or "").strip() or None,
                "collected_at": now,
                "updated_at": now,
            }
        )
    if not rows:
        return 0
    stmt = pg_insert(WorkComment).values(rows)
    stmt = stmt.on_conflict_do_update(
        constraint="work_comments_platform_key",
        set_={
            "text": stmt.excluded.text,
            "parent_comment_id": stmt.excluded.parent_comment_id,
            "like_count": stmt.excluded.like_count,
            "reply_count": stmt.excluded.reply_count,
            "published_at": stmt.excluded.published_at,
            "author_key": stmt.excluded.author_key,
            "collected_at": stmt.excluded.collected_at,
            "updated_at": stmt.excluded.updated_at,
        },
    )
    await session.execute(stmt)
    return len(rows)


async def complete_comment_sync(
    session: AsyncSession,
    device: BrowserDeviceContext,
    *,
    job_id: UUID,
    payload: CommentSyncCompleteIn,
) -> CommentSyncJob:
    row = await _locked_comment_sync(
        session,
        device=device,
        job_id=job_id,
        lease_id=payload.lease_id,
        fencing_token=payload.fencing_token,
    )
    now = _now()

    if payload.outcome != "SUCCEEDED":
        code = payload.error_code or "COMMENT_SYNC_FAILED"
        row.state = CommentSyncJobState.FAILED
        row.error_code = code
        row.error_message = payload.error_message or "评论采集失败"
        row.completed_at = now
        row.lease_id = None
        row.lease_expires_at = None
        row.heartbeat_at = None
        account = await session.get(PlatformAccount, row.platform_account_id)
        if account is not None:
            account.last_checked_at = now
            if _is_auth_error(code):
                account.status = PlatformAccountStatus.AUTH_REQUIRED
            elif _is_layout_error(code):
                account.status = PlatformAccountStatus.LAYOUT_CHANGED
        await session.flush()
        await session.refresh(row)
        return row

    work = await session.get(AuthorWork, row.work_id)
    if work is None:  # 作品被删：任务失败，不假装成功
        row.state = CommentSyncJobState.FAILED
        row.error_code = "COMMENT_SYNC_WORK_GONE"
        row.error_message = "作品已不存在"
        row.completed_at = now
        row.lease_id = None
        row.lease_expires_at = None
        row.heartbeat_at = None
        await session.flush()
        await session.refresh(row)
        return row

    written = await _upsert_comments(session, work=work, items=payload.items, now=now)

    account = await session.get(PlatformAccount, row.platform_account_id)
    if account is not None:
        account.status = PlatformAccountStatus.READY
        account.last_checked_at = now

    row.state = CommentSyncJobState.SUCCEEDED
    row.result_summary = {
        "items": written,
        "has_more": payload.has_more,
    }
    row.error_code = None
    row.error_message = None
    row.completed_at = now
    row.lease_id = None
    row.lease_expires_at = None
    row.heartbeat_at = None
    await session.flush()

    # 续页：这一轮还有下一页且预算没用完 → 再排一个 BACKFILL（预算减 1）。
    if payload.has_more and payload.cursor and row.page_limit > 1:
        session.add(
            CommentSyncJob(
                workspace_id=row.workspace_id,
                work_id=row.work_id,
                author_id=row.author_id,
                platform_account_id=row.platform_account_id,
                device_id=row.device_id,
                platform=row.platform,
                state=CommentSyncJobState.SCHEDULED,
                reason=CommentSyncReason.BACKFILL,
                page_limit=min(row.page_limit - 1, 20),
                cursor=payload.cursor,
            )
        )
    await commit_phase(session)
    return row


# --------------------------------------------------------------------------- 读接口


async def list_comments(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    author_id: UUID,
    work_id: UUID | None = None,
    limit: int = 50,
) -> list[WorkCommentOut]:
    stmt = select(WorkComment).where(
        WorkComment.workspace_id == workspace_id,
        WorkComment.author_id == author_id,
    )
    if work_id is not None:
        stmt = stmt.where(WorkComment.work_id == work_id)
    stmt = stmt.order_by(
        WorkComment.like_count.desc().nullslast(),
        WorkComment.published_at.desc().nullslast(),
        WorkComment.created_at.desc(),
    ).limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [WorkCommentOut.model_validate(row) for row in rows]


__all__ = [
    "AUTO_COMMENT_MAX_PER_SYNC",
    "DEFAULT_AUTHOR_WORK_LIMIT",
    "MAX_SYNC_ATTEMPTS",
    "claim_next_comment_sync",
    "complete_comment_sync",
    "enqueue_author_comment_sync",
    "enqueue_comment_sync",
    "enqueue_comment_sync_for_new_works",
    "heartbeat_comment_sync",
    "list_comments",
]

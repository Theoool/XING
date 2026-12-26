"""作者追踪领域服务（author tracking，T1.1）。

与平台无关的领域层：CRUD、同步任务的入队/领取/续租/完成、作品 upsert、
指标快照、新作品事件、续页（backfill）与失败退避。平台差异全部留在
browser-worker 的 adapter 里（它回传归一化后的 ``AuthorWorkItem``）。
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.core.errors import ApiError
from xing.db.transaction import commit_phase
from xing.models.author import (
    AuthorSyncJob,
    AuthorSyncJobState,
    AuthorSyncReason,
    AuthorWork,
    AuthorWorkSnapshot,
    TrackedAuthor,
    TrackedAuthorStatus,
)
from xing.models.browser import PlatformAccount, PlatformAccountStatus
from xing.schemas.author import AuthorCreateIn, AuthorUpdateIn
from xing.schemas.browser_author_sync import (
    AuthorProfileSnapshot,
    AuthorSyncCompleteIn,
    AuthorSyncHeartbeatIn,
    ClaimedAuthorSyncJobOut,
)
from xing.schemas.browser_publishing import PlatformAccountOut
from xing.services import activity_service, author_body_service, author_cover, comment_service
from xing.services.browser_device_service import BrowserDeviceContext
from xing.sources.registry import get_capability

#: 一个同步任务最多被领取几次（租约过期 / 失败重试的上限）。
MAX_SYNC_ATTEMPTS = 3
#: auto_chase 开时，单次同步最多自动追几条新作品（防一次 20 条全新把队列打爆）。
AUTO_CHASE_MAX_PER_SYNC = 3
#: 连续失败退避的封顶（秒）：8 小时。
BACKOFF_CAP_SECONDS = 8 * 3600
#: tracked_authors.platform → platform_accounts.platform（大写枚举）
_ACCOUNT_PLATFORM = {"douyin": "DOUYIN", "wechat_mp": "WECHAT"}
_DOUYIN_AUTHOR_URL = re.compile(r"douyin\.com/user/([A-Za-z0-9_-]+)")
_OPEN_JOB_STATES = (AuthorSyncJobState.SCHEDULED, AuthorSyncJobState.COLLECTING)


log = structlog.get_logger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def _interval_floor(platform: str) -> int:
    cap = get_capability(platform)
    if cap is None:
        return settings.author_sync_min_interval_seconds
    return max(settings.author_sync_min_interval_seconds, cap.min_interval_seconds)


def _jitter(interval_seconds: int, key: str) -> int:
    """±10% 的确定性抖动：同一个作者每次落在同一个点，一批作者不会同一秒到期。"""
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    ratio = int.from_bytes(digest[:2], "big") / 65535.0
    return int(interval_seconds * (0.9 + 0.2 * ratio))


def _backoff(interval_seconds: int, consecutive_failures: int) -> int:
    """连续 2 次失败起指数退避（×2），封顶 8 小时。"""
    if consecutive_failures < 2:
        return interval_seconds
    return min(
        BACKOFF_CAP_SECONDS,
        interval_seconds * (2 ** min(consecutive_failures - 1, 10)),
    )


def _extract_wechat_biz(url: str) -> str | None:
    """从公众号文章链接里取 ``__biz`` —— 它与 mp 后台 appmsg 接口的 ``fakeid`` 同值。"""
    try:
        values = parse_qs(urlsplit(url).query).get("__biz") or []
    except ValueError:
        return None
    if not values:
        return None
    biz = values[0].strip()
    return biz or None


#: 公众号作者尚未解析出 fakeid 时的占位前缀（browser-worker 据此触发 searchbiz / 文章页解析）。
PENDING_AUTHOR_ID_PREFIX = "pending:"
_WECHAT_NAME_PENDING_PREFIX = "pending:wechat:"
_WECHAT_URL_PENDING_PREFIX = "pending:url:"


def _hash_placeholder(prefix: str, seed: str) -> str:
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]
    return f"{prefix}{digest}"


def _wechat_author_id(platform_author_id: str, url: str, nickname: str) -> str:
    """公众号 author id：显式 fakeid → 文章链接 __biz → 占位（待 worker 解析）。"""
    if platform_author_id and not platform_author_id.startswith(PENDING_AUTHOR_ID_PREFIX):
        return platform_author_id
    if url and "mp.weixin.qq.com" in url:
        biz = _extract_wechat_biz(url)
        if biz is not None:
            return biz
        # 短文章链接 / 不带 __biz 的链接：先存占位，browser-worker 打开文章页解析。
        return _hash_placeholder(_WECHAT_URL_PENDING_PREFIX, url)
    if nickname:
        # 只给名称：browser-worker 调 mp 后台 searchbiz 解析 fakeid + 资料快照。
        return _hash_placeholder(_WECHAT_NAME_PENDING_PREFIX, nickname)
    raise ApiError(
        422,
        "AUTHOR_URL_UNRECOGNIZED",
        "公众号需要文章链接、fakeid 或名称（链接里没有 __biz 时请改用公众号名称添加）",
    )


def _resolve_identity(payload: AuthorCreateIn) -> tuple[str, str]:
    """从 ``platform`` + 链接 / id / 名称解析出 (platform, platform_author_id)。

    - 抖音：主页链接 ``douyin.com/user/<sec_uid>`` 或 ``platform_author_id``
    - 公众号：文章链接里的 ``__biz`` → fakeid；无 ``__biz`` 的短链 → ``pending:url:`` 占位；
      只有名称 → ``pending:wechat:`` 占位（worker 用 searchbiz 解析）
    - 未显式给 ``platform``：保持旧行为——有 id 或抖音链接按抖音；mp 链接 / 仅名称按公众号
    """
    platform = payload.platform
    explicit_id = (payload.platform_author_id or "").strip()
    url = (payload.url or "").strip()
    nickname = (payload.nickname or "").strip()

    if platform == "wechat_mp":
        return "wechat_mp", _wechat_author_id(explicit_id, url, nickname)

    if platform == "douyin":
        if explicit_id:
            return "douyin", explicit_id
        match = _DOUYIN_AUTHOR_URL.search(url)
        if match is not None:
            return "douyin", match.group(1)
        raise ApiError(
            422,
            "AUTHOR_URL_UNRECOGNIZED",
            "无法从链接里解析出抖音作者 id（暂不支持按名称添加抖音作者）",
        )

    if explicit_id:
        return "douyin", explicit_id
    if url and "mp.weixin.qq.com" in url:
        return "wechat_mp", _wechat_author_id("", url, nickname)
    if url and "douyin.com" in url:
        match = _DOUYIN_AUTHOR_URL.search(url)
        if match is not None:
            return "douyin", match.group(1)
        raise ApiError(422, "AUTHOR_URL_UNRECOGNIZED", "无法从链接里解析出抖音作者 id")
    if nickname and not url:
        return "wechat_mp", _wechat_author_id("", url, nickname)
    raise ApiError(422, "AUTHOR_URL_UNRECOGNIZED", "无法识别这个链接属于哪个平台")


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


async def create_tracked_author(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: AuthorCreateIn,
) -> TrackedAuthor:
    """添加追踪作者；成功后可立即排一次同步（没有绑定平台账号则先搁置）。"""
    platform, platform_author_id = _resolve_identity(payload)
    nickname = (payload.nickname or "").strip() or None
    cap = get_capability(platform)
    if cap is None:
        raise ApiError(422, "AUTHOR_PLATFORM_UNSUPPORTED", f"暂不支持追踪该平台：{platform}")
    interval = payload.sync_interval_seconds or settings.author_sync_default_interval_seconds
    floor = _interval_floor(platform)
    if interval < floor:
        raise ApiError(422, "AUTHOR_SYNC_INTERVAL_TOO_SHORT", f"同步间隔不能短于 {floor} 秒")

    now = _now()
    author = TrackedAuthor(
        workspace_id=workspace_id,
        platform=platform,
        platform_author_id=platform_author_id,
        url=(payload.url or "").strip() or None,
        # 按名称添加时先存搜索词；worker 解析成功后由 profile 覆盖为真实昵称。
        nickname=nickname,
        status=TrackedAuthorStatus.ACTIVE,
        sync_interval_seconds=interval,
        next_sync_at=now,
        auto_chase=payload.auto_chase,
        is_own_account=payload.is_own_account,
        collect_transcripts=payload.collect_transcripts,
        created_by=user_id,
    )
    try:
        async with session.begin_nested():
            session.add(author)
            await session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "AUTHOR_ALREADY_TRACKED", "这个作者已经在追踪列表里了") from exc
    await session.flush()
    await session.refresh(author)

    # 立即排一次手动同步（需要已有同平台的 platform account；没有就等调度）。
    await enqueue_author_sync(
        session, author=author, reason=AuthorSyncReason.MANUAL, page_limit=1
    )
    return author


async def list_tracked_authors(session: AsyncSession, workspace_id: UUID) -> list[TrackedAuthor]:
    rows = await session.execute(
        select(TrackedAuthor)
        .where(TrackedAuthor.workspace_id == workspace_id)
        .order_by(TrackedAuthor.created_at.desc(), TrackedAuthor.id.desc())
    )
    return list(rows.scalars())


async def get_tracked_author(
    session: AsyncSession, *, workspace_id: UUID, author_id: UUID
) -> TrackedAuthor:
    author = await session.scalar(
        select(TrackedAuthor).where(
            TrackedAuthor.id == author_id, TrackedAuthor.workspace_id == workspace_id
        )
    )
    if author is None:
        raise ApiError(404, "AUTHOR_NOT_FOUND", "追踪的作者不存在")
    return author


async def update_tracked_author(
    session: AsyncSession, *, author: TrackedAuthor, payload: AuthorUpdateIn
) -> TrackedAuthor:
    if payload.sync_interval_seconds is not None:
        floor = _interval_floor(author.platform)
        if payload.sync_interval_seconds < floor:
            raise ApiError(422, "AUTHOR_SYNC_INTERVAL_TOO_SHORT", f"同步间隔不能短于 {floor} 秒")
        author.sync_interval_seconds = payload.sync_interval_seconds
    if payload.auto_chase is not None:
        author.auto_chase = payload.auto_chase
    if payload.is_own_account is not None:
        author.is_own_account = payload.is_own_account
    if payload.collect_transcripts is not None:
        author.collect_transcripts = payload.collect_transcripts
    if payload.status is not None:
        author.status = payload.status
        if payload.status == TrackedAuthorStatus.ACTIVE:
            # 恢复：清掉退避与错误，立刻到期。
            author.consecutive_failures = 0
            author.last_error = None
            author.next_sync_at = _now()
    await session.flush()
    await session.refresh(author)
    return author


async def delete_tracked_author(session: AsyncSession, *, author: TrackedAuthor) -> None:
    await session.delete(author)
    await session.flush()


# ---------------------------------------------------------------------------
# 入队 / 调度
# ---------------------------------------------------------------------------


async def _resolve_sync_account(
    session: AsyncSession, *, author: TrackedAuthor
) -> PlatformAccount | None:
    """该 workspace 下同平台的第一个 platform account（优先 READY）。"""
    account_platform = _ACCOUNT_PLATFORM.get(author.platform)
    if account_platform is None:
        return None
    return await session.scalar(
        select(PlatformAccount)
        .where(
            PlatformAccount.workspace_id == author.workspace_id,
            PlatformAccount.platform == account_platform,
        )
        .order_by((PlatformAccount.status == "READY").desc(), PlatformAccount.created_at.asc())
        .limit(1)
    )


async def _has_open_job(session: AsyncSession, author_id: UUID) -> bool:
    found = await session.scalar(
        select(AuthorSyncJob.id)
        .where(AuthorSyncJob.author_id == author_id, AuthorSyncJob.state.in_(_OPEN_JOB_STATES))
        .limit(1)
    )
    return found is not None


async def enqueue_author_sync(
    session: AsyncSession,
    *,
    author: TrackedAuthor,
    reason: str = AuthorSyncReason.SCHEDULE,
    page_limit: int = 1,
    cursor: str | None = None,
) -> AuthorSyncJob | None:
    """给作者排一个同步任务。

    同一作者同时只允许一个未完成任务（DB 的 partial unique index）；
    已有未完成 / 没有可用的 platform account 时返回 None（不报错）。
    """
    if await _has_open_job(session, author.id):
        return None
    account = await _resolve_sync_account(session, author=author)
    if account is None:
        return None
    cap = get_capability(author.platform)
    max_pages = min(cap.max_pages_per_sync if cap else 1, settings.author_sync_max_pages)
    job = AuthorSyncJob(
        workspace_id=author.workspace_id,
        author_id=author.id,
        platform_account_id=account.id,
        device_id=account.device_id,
        state=AuthorSyncJobState.SCHEDULED,
        reason=reason,
        page_limit=max(1, min(page_limit, max_pages)),
        cursor=cursor,
    )
    try:
        async with session.begin_nested():
            session.add(job)
            await session.flush()
    except IntegrityError:
        return None
    await session.flush()
    await session.refresh(job)
    return job


async def enqueue_due_author_sync(
    session: AsyncSession, *, limit: int | None = None
) -> int:
    """调度器一轮：把到期（next_sync_at <= now）的 ACTIVE 作者排成同步任务。

    返回本轮新排的任务数。排出后把 ``next_sync_at`` 推到下一个周期（带 ±10% 抖动），
    这样同一批作者不会每秒重复到期；没有可用 platform account 的作者会被推后
    一个最小间隔再试（避免每个 tick 空转）。
    """
    batch = limit if limit is not None else settings.author_sync_batch_size
    now = _now()
    rows = list(
        (
            await session.execute(
                select(TrackedAuthor)
                .where(
                    TrackedAuthor.status == TrackedAuthorStatus.ACTIVE,
                    TrackedAuthor.next_sync_at.is_not(None),
                    TrackedAuthor.next_sync_at <= now,
                )
                .order_by(TrackedAuthor.next_sync_at.asc(), TrackedAuthor.id.asc())
                .with_for_update(skip_locked=True)
                .limit(batch)
            )
        ).scalars()
    )
    scheduled = 0
    for author in rows:
        if await _has_open_job(session, author.id):
            continue
        account = await _resolve_sync_account(session, author=author)
        if account is None:
            author.next_sync_at = now + timedelta(
                seconds=settings.author_sync_min_interval_seconds
            )
            continue
        cap = get_capability(author.platform)
        max_pages = min(cap.max_pages_per_sync if cap else 1, settings.author_sync_max_pages)
        session.add(
            AuthorSyncJob(
                workspace_id=author.workspace_id,
                author_id=author.id,
                platform_account_id=account.id,
                device_id=account.device_id,
                state=AuthorSyncJobState.SCHEDULED,
                reason=AuthorSyncReason.SCHEDULE,
                page_limit=max(1, min(1, max_pages)),
            )
        )
        author.next_sync_at = now + timedelta(
            seconds=_jitter(author.sync_interval_seconds, str(author.id))
        )
        scheduled += 1
    await session.flush()
    return scheduled


# ---------------------------------------------------------------------------
# browser-agent 协议：claim / heartbeat / complete
# ---------------------------------------------------------------------------


async def _reclaim_expired_author_sync(session: AsyncSession, device_id: UUID) -> None:
    now = _now()
    rows = list(
        (
            await session.execute(
                select(AuthorSyncJob)
                .where(
                    AuthorSyncJob.device_id == device_id,
                    AuthorSyncJob.state == AuthorSyncJobState.COLLECTING,
                    AuthorSyncJob.lease_expires_at.is_not(None),
                    AuthorSyncJob.lease_expires_at < now,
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
            row.state = AuthorSyncJobState.SCHEDULED
            row.error_code = "AUTHOR_SYNC_LEASE_EXPIRED"
            row.error_message = "同步租约过期，稍后重试"
        else:
            row.state = AuthorSyncJobState.FAILED
            row.completed_at = now
            row.error_code = "AUTHOR_SYNC_LEASE_EXPIRED"
            row.error_message = "同步多次超时，已停止重试"


async def claim_next_author_sync(
    session: AsyncSession, device: BrowserDeviceContext
) -> ClaimedAuthorSyncJobOut | None:
    await _reclaim_expired_author_sync(session, device.device_id)
    now = _now()
    row = await session.scalar(
        select(AuthorSyncJob)
        .where(
            AuthorSyncJob.device_id == device.device_id,
            AuthorSyncJob.state == AuthorSyncJobState.SCHEDULED,
        )
        .order_by(AuthorSyncJob.created_at.asc(), AuthorSyncJob.id.asc())
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if row is None:
        await session.flush()
        return None

    author = await session.get(TrackedAuthor, row.author_id)
    account = await session.get(PlatformAccount, row.platform_account_id)
    if author is None or account is None or account.device_id != device.device_id:
        await session.flush()
        raise ApiError(409, "AUTHOR_SYNC_TARGET_MISMATCH", "同步目标与设备不一致")

    lease_id = uuid4()
    row.state = AuthorSyncJobState.COLLECTING
    row.lease_id = lease_id
    row.fencing_token = row.attempt_count + 1
    row.attempt_count += 1
    row.lease_expires_at = now + timedelta(seconds=settings.author_sync_lease_seconds)
    row.heartbeat_at = now
    row.error_code = None
    row.error_message = None
    await session.flush()
    await session.refresh(row)

    return ClaimedAuthorSyncJobOut(
        id=row.id,
        workspace_id=row.workspace_id,
        author_id=row.author_id,
        platform=author.platform,
        platform_author_id=author.platform_author_id,
        author_url=author.url,
        author_nickname=author.nickname,
        page_limit=row.page_limit,
        cursor=row.cursor,
        lease_id=lease_id,
        fencing_token=row.fencing_token,
        lease_expires_at=row.lease_expires_at,
        account=PlatformAccountOut.model_validate(account),
    )


async def _locked_author_sync(
    session: AsyncSession,
    *,
    device: BrowserDeviceContext,
    job_id: UUID,
    lease_id: UUID,
    fencing_token: int,
) -> AuthorSyncJob:
    now = _now()
    row = await session.scalar(
        select(AuthorSyncJob)
        .where(
            AuthorSyncJob.id == job_id,
            AuthorSyncJob.device_id == device.device_id,
            AuthorSyncJob.state == AuthorSyncJobState.COLLECTING,
            AuthorSyncJob.lease_id == lease_id,
            AuthorSyncJob.fencing_token == fencing_token,
            AuthorSyncJob.lease_expires_at > now,
        )
        .with_for_update()
    )
    if row is None:
        raise ApiError(409, "AUTHOR_SYNC_LEASE_LOST", "同步任务租约已失效")
    return row


async def heartbeat_author_sync(
    session: AsyncSession,
    device: BrowserDeviceContext,
    *,
    job_id: UUID,
    payload: AuthorSyncHeartbeatIn,
) -> datetime:
    row = await _locked_author_sync(
        session,
        device=device,
        job_id=job_id,
        lease_id=payload.lease_id,
        fencing_token=payload.fencing_token,
    )
    now = _now()
    row.heartbeat_at = now
    row.lease_expires_at = now + timedelta(seconds=settings.author_sync_lease_seconds)
    await session.flush()
    assert row.lease_expires_at is not None
    return row.lease_expires_at


def _apply_profile(author: TrackedAuthor, profile: AuthorProfileSnapshot) -> None:
    for field in (
        "nickname",
        "avatar_url",
        "signature",
        "follower_count",
        "following_count",
        "total_likes",
        "work_count",
    ):
        value = getattr(profile, field)
        if value is not None:
            setattr(author, field, value)


async def _record_snapshot(
    session: AsyncSession, *, work: AuthorWork, stats: dict[str, int], now: datetime
) -> None:
    """同值去重：与最近一条快照完全相同就不落新行。"""
    if not stats:
        return
    latest = await session.scalar(
        select(AuthorWorkSnapshot)
        .where(AuthorWorkSnapshot.work_id == work.id)
        .order_by(AuthorWorkSnapshot.captured_at.desc(), AuthorWorkSnapshot.id.desc())
        .limit(1)
    )
    if latest is not None and latest.stats == stats:
        return
    session.add(
        AuthorWorkSnapshot(
            workspace_id=work.workspace_id,
            work_id=work.id,
            captured_at=now,
            stats=stats,
            source="SYNC",
        )
    )


async def _upsert_works(
    session: AsyncSession,
    *,
    author: TrackedAuthor,
    payload: AuthorSyncCompleteIn,
    now: datetime,
) -> tuple[list[AuthorWork], list[tuple[AuthorWork, str]]]:
    """把一页作品写进 author_works（upsert）。

    返回 ``(本次新出现的作品, 还要拷封面的 (work, cover_url) 列表)``：
    平台封面 URL 是带签名的短时效链接，必须在本次请求里趁热下进 MinIO。
    """
    new_works: list[AuthorWork] = []
    cover_tasks: list[tuple[AuthorWork, str]] = []
    for item in payload.items:
        stats = item.stats.model_dump(exclude_none=True) if item.stats is not None else {}
        media = item.media.model_dump(exclude_none=True) if item.media is not None else {}
        work = await session.scalar(
            select(AuthorWork).where(
                AuthorWork.author_id == author.id,
                AuthorWork.platform_work_id == item.work_id,
            )
        )
        if work is None:
            work = AuthorWork(
                workspace_id=author.workspace_id,
                author_id=author.id,
                platform=author.platform,
                platform_work_id=item.work_id,
                url=item.url,
                title=item.title or "",
                description=item.description or "",
                duration_ms=item.duration_ms,
                published_at=item.published_at,
                media_kind=item.media_kind,
                is_pinned=item.is_pinned,
                tags=list(item.tags),
                media_urls=media,
                first_seen_at=now,
                last_seen_at=now,
            )
            session.add(work)
            await session.flush()
            new_works.append(work)
        else:
            work.url = item.url
            work.title = item.title or work.title
            work.description = item.description or work.description
            if item.duration_ms is not None:
                work.duration_ms = item.duration_ms
            work.published_at = item.published_at or work.published_at
            work.media_kind = item.media_kind
            work.is_pinned = item.is_pinned
            work.tags = list(item.tags) or work.tags
            if media:
                work.media_urls = media
            work.is_available = True
            work.last_seen_at = now
        author_body_service.fill_caption_body(work)
        await _record_snapshot(session, work=work, stats=stats, now=now)
        if item.cover_url and not work.cover_key:
            cover_tasks.append((work, item.cover_url))
    return new_works, cover_tasks


async def _auto_chase_new_works(author: TrackedAuthor, new_works: list[AuthorWork]) -> int:
    """auto_chase 开：给本次新作品各建一份追爆款报告。

    用独立的 workspace-scoped 会话；失败只记日志，不影响同步提交。
    """
    if author.created_by is None or not new_works:
        return 0
    # 延迟 import：避免模块级循环（viral_service 也引用 author 模型）
    from xing.db.worker import WorkerSession, bind_worker_tenant
    from xing.services import viral_service

    created = 0
    with bind_worker_tenant(workspace_id=author.workspace_id, user_id=author.created_by):
        async with WorkerSession() as wsession:
            for work in new_works[:AUTO_CHASE_MAX_PER_SYNC]:
                try:
                    await viral_service.create_report_from_author_work(
                        wsession,
                        workspace_id=author.workspace_id,
                        user_id=author.created_by,
                        author=author,
                        work=work,
                    )
                    created += 1
                except Exception:  # noqa: BLE001 - 自动追爆款失败不能影响同步提交
                    log.warning(
                        "author.auto_chase_failed",
                        author_id=str(author.id),
                        work_id=str(work.id),
                    )
    return created


async def complete_author_sync(
    session: AsyncSession,
    device: BrowserDeviceContext,
    *,
    job_id: UUID,
    payload: AuthorSyncCompleteIn,
) -> AuthorSyncJob:
    row = await _locked_author_sync(
        session,
        device=device,
        job_id=job_id,
        lease_id=payload.lease_id,
        fencing_token=payload.fencing_token,
    )
    now = _now()
    author = await session.get(TrackedAuthor, row.author_id)
    if author is None:
        await session.flush()
        raise ApiError(409, "AUTHOR_SYNC_TARGET_MISMATCH", "同步目标已不存在")

    if payload.outcome != "SUCCEEDED":
        code = payload.error_code or "AUTHOR_SYNC_FAILED"
        message = payload.error_message or "作者同步失败"
        row.state = AuthorSyncJobState.FAILED
        row.error_code = code
        row.error_message = message
        row.completed_at = now
        row.lease_id = None
        row.lease_expires_at = None
        row.heartbeat_at = None
        author.consecutive_failures += 1
        author.last_error = {"code": code, "message": message, "at": now.isoformat()}
        if code == "AUTH_REQUIRED":
            author.status = TrackedAuthorStatus.AUTH_REQUIRED
        author.next_sync_at = now + timedelta(
            seconds=_backoff(author.sync_interval_seconds, author.consecutive_failures)
        )
        # 回写 platform_account 状态：作者同步是这条 profile 的又一次「实测」。
        account = await session.get(PlatformAccount, row.platform_account_id)
        if account is not None:
            account.last_checked_at = now
            if code == "AUTH_REQUIRED":
                account.status = PlatformAccountStatus.AUTH_REQUIRED
            elif code == "LAYOUT_CHANGED":
                account.status = PlatformAccountStatus.LAYOUT_CHANGED
        await session.flush()
        await session.refresh(row)
        return row

    # 公众号按名称 / 短链添加时，worker 解析出的真实 fakeid 回写到作者记录。
    resolved_id = (payload.resolved_author_id or "").strip()
    if resolved_id and resolved_id != author.platform_author_id:
        conflict = await session.scalar(
            select(TrackedAuthor.id).where(
                TrackedAuthor.workspace_id == author.workspace_id,
                TrackedAuthor.platform == author.platform,
                TrackedAuthor.platform_author_id == resolved_id,
                TrackedAuthor.id != author.id,
            )
        )
        if conflict is not None:
            message = "解析到的公众号已经在追踪列表里"
            row.state = AuthorSyncJobState.FAILED
            row.error_code = "AUTHOR_ALREADY_TRACKED"
            row.error_message = message
            row.completed_at = now
            row.lease_id = None
            row.lease_expires_at = None
            row.heartbeat_at = None
            author.status = TrackedAuthorStatus.ERROR
            author.last_error = {
                "code": "AUTHOR_ALREADY_TRACKED",
                "message": message,
                "at": now.isoformat(),
            }
            author.next_sync_at = None
            await session.flush()
            await session.refresh(row)
            return row
        author.platform_author_id = resolved_id

    new_works, cover_tasks = await _upsert_works(session, author=author, payload=payload, now=now)
    if payload.profile is not None:
        _apply_profile(author, payload.profile)
    author.last_sync_at = now
    author.last_success_at = now
    author.consecutive_failures = 0
    author.last_error = None
    if author.status == TrackedAuthorStatus.AUTH_REQUIRED:
        author.status = TrackedAuthorStatus.ACTIVE
    author.next_sync_at = now + timedelta(
        seconds=_jitter(author.sync_interval_seconds, str(author.id))
    )

    # 作者同步成功 → 这条 profile 的登录态 / 页面结构是好的（account 从「未验证」变「正常」）。
    account = await session.get(PlatformAccount, row.platform_account_id)
    if account is not None:
        account.status = PlatformAccountStatus.READY
        account.last_checked_at = now

    row.state = AuthorSyncJobState.SUCCEEDED
    row.result_summary = {
        "items": len(payload.items),
        "new": len(new_works),
        "has_more": payload.has_more,
    }
    if resolved_id:
        row.result_summary["resolved_author_id"] = resolved_id
    row.error_code = None
    row.error_message = None
    row.completed_at = now
    row.lease_id = None
    row.lease_expires_at = None
    row.heartbeat_at = None
    await session.flush()

    for work in new_works:
        await activity_service.record(
            session,
            workspace_id=author.workspace_id,
            actor_id=None,
            source="douyin_author",
            event_type="author.new_work",
            importance=2,
            entity_type="author_work",
            entity_id=work.id,
            payload={
                "author_id": str(author.id),
                "work_id": work.platform_work_id,
                "title": work.title[:200],
                "url": work.url,
            },
            dedupe_key=f"author:{author.id}:work:{work.platform_work_id}",
        )

    # 深翻页：这一轮还有下一页且预算没用完 → 续排一个 BACKFILL（预算减 1）。
    if payload.has_more and payload.cursor and row.page_limit > 1:
        cap = get_capability(author.platform)
        max_pages = min(cap.max_pages_per_sync if cap else 1, settings.author_sync_max_pages)
        session.add(
            AuthorSyncJob(
                workspace_id=row.workspace_id,
                author_id=row.author_id,
                platform_account_id=row.platform_account_id,
                device_id=row.device_id,
                state=AuthorSyncJobState.SCHEDULED,
                reason=AuthorSyncReason.BACKFILL,
                page_limit=min(row.page_limit - 1, max_pages),
                cursor=payload.cursor,
            )
        )
    await commit_phase(session)

    # 封面：平台外链短时效 → 趁热拷进 MinIO（失败不阻断，cover_key 留空下次再试）。
    if cover_tasks:
        await author_cover.cache_covers(session, cover_tasks)

    # auto_chase：本次新出现的作品 → 自动各建一份「追爆款」报告。
    if author.auto_chase and new_works:
        await _auto_chase_new_works(author, new_works)

    # collect_comments 开：本次新出现的作品 → 自动排评论采集（传本次任务的 account）。
    if author.collect_comments and new_works:
        account = await session.get(PlatformAccount, row.platform_account_id)
        if account is not None:
            await comment_service.enqueue_comment_sync_for_new_works(
                session, works=new_works, account=account
            )

    # 正文（公众号）：新出现的文章 → 排 fetch_author_body（独立会话写 tasks）。
    if new_works:
        await author_body_service.auto_enqueue_for_author_sync(author=author, works=new_works)

    return row


# ---------------------------------------------------------------------------
# 读接口（给 REST API 用）
# ---------------------------------------------------------------------------


async def list_author_works(
    session: AsyncSession,
    *,
    author_id: UUID,
    limit: int = 20,
    cursor: str | None = None,
) -> tuple[list[AuthorWork], str | None]:
    """按发布时间倒序分页；``cursor`` 是偏移量的十进制字符串。"""
    offset = 0
    if cursor:
        try:
            offset = int(cursor)
        except ValueError as exc:
            raise ApiError(422, "AUTHOR_CURSOR_INVALID", "无效的分页游标") from exc
        if offset < 0:
            raise ApiError(422, "AUTHOR_CURSOR_INVALID", "无效的分页游标")
    rows = list(
        (
            await session.execute(
                select(AuthorWork)
                .where(AuthorWork.author_id == author_id)
                .order_by(
                    AuthorWork.published_at.desc().nulls_last(),
                    AuthorWork.id.desc(),
                )
                .offset(offset)
                .limit(limit + 1)
            )
        ).scalars()
    )
    if len(rows) > limit:
        return rows[:limit], str(offset + limit)
    return rows, None


async def list_work_snapshots(
    session: AsyncSession, *, work_id: UUID
) -> list[AuthorWorkSnapshot]:
    rows = await session.execute(
        select(AuthorWorkSnapshot)
        .where(AuthorWorkSnapshot.work_id == work_id)
        .order_by(AuthorWorkSnapshot.captured_at.asc(), AuthorWorkSnapshot.id.asc())
    )
    return list(rows.scalars())


__all__ = [
    "BACKOFF_CAP_SECONDS",
    "MAX_SYNC_ATTEMPTS",
    "claim_next_author_sync",
    "complete_author_sync",
    "create_tracked_author",
    "delete_tracked_author",
    "enqueue_author_sync",
    "enqueue_due_author_sync",
    "get_tracked_author",
    "heartbeat_author_sync",
    "list_author_works",
    "list_tracked_authors",
    "list_work_snapshots",
    "update_tracked_author",
]

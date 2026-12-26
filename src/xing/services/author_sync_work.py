"""Persistence helpers for author-sync work items and profile snapshots."""

from __future__ import annotations

from datetime import datetime

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.author import AuthorWork, AuthorWorkSnapshot, TrackedAuthor
from xing.schemas.browser_author_sync import AuthorProfileSnapshot, AuthorSyncCompleteIn
from xing.services import author_body_service

log = structlog.get_logger(__name__)

#: auto_chase 开时，单次同步最多自动追几条新作品（防一次 20 条全新把队列打爆）。
AUTO_CHASE_MAX_PER_SYNC = 3


def apply_profile(author: TrackedAuthor, profile: AuthorProfileSnapshot) -> None:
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


async def record_snapshot(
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


async def upsert_works(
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
        await record_snapshot(session, work=work, stats=stats, now=now)
        if item.cover_url and not work.cover_key:
            cover_tasks.append((work, item.cover_url))
    return new_works, cover_tasks


async def auto_chase_new_works(author: TrackedAuthor, new_works: list[AuthorWork]) -> int:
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

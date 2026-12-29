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

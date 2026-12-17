"""Canonical RSS feed 缓存：URL 级抓取状态、条目去重与单飞租约。

同一个 feed URL 会被多个工作区订阅。抓取与去重只和 URL 有关，与租户无关：

- ``rss_feeds``：每个规范化 URL 一行，保存条件 GET 指纹、最后抓取/失败状态
  和单飞租约；
- ``rss_feed_items``：解析后的条目缓存，按 ``(feed_id, external_id)`` 去重，
  内容变化时才推进 ``updated_at``；
- ``rss_sources`` 仍是工作区订阅：过滤规则、启用状态、``next_run_at`` 与事件
  归属都在租户侧。

两张全局表不含任何租户数据，不启用 RLS；租户边界仍由 ``rss_sources`` 与
``external_events`` 的 RLS 保证。
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.rss import RssFeed, RssFeedItem, RssSource
from xing.rss.parser import FeedItem


def normalize_feed_url(url: str) -> str:
    """保守规范化：只改主机大小写、默认端口、空路径与 fragment。

    query 与路径语义不动 —— 有些 feed 的 query 就是订阅参数，过度清洗会
    把两个不同订阅合成一个。
    """
    raw = url.strip()
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    if not parts.scheme or not parts.hostname:
        return raw
    scheme = parts.scheme.lower()
    host = parts.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        host = f"{host}:{port}"
    path = parts.path or "/"
    return urlunsplit((scheme, host, path, parts.query, ""))


def feed_content_hash(item: FeedItem) -> str:
    parts = [
        item.external_id,
        item.title,
        item.summary or "",
        item.url or "",
        item.published_at.isoformat() if item.published_at else "",
        item.author or "",
        "\x1e".join(sorted(item.categories)),
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


async def get_or_create_feed(session: AsyncSession, *, url: str) -> RssFeed:
    """按规范化 URL 取得或创建 canonical feed（不提交事务）。"""
    normalized = normalize_feed_url(url)
    feed = (
        await session.execute(select(RssFeed).where(RssFeed.url == normalized))
    ).scalar_one_or_none()
    if feed is not None:
        return feed

    inserted_id = await session.scalar(
        pg_insert(RssFeed)
        .values(url=normalized)
        .on_conflict_do_nothing(index_elements=["url"])
        .returning(RssFeed.id)
    )
    if inserted_id is not None:
        feed = await session.get(RssFeed, inserted_id)
    else:
        feed = (
            await session.execute(select(RssFeed).where(RssFeed.url == normalized))
        ).scalar_one_or_none()
    if feed is None:
        raise RuntimeError(f"无法创建 canonical feed: {normalized}")
    return feed


async def try_acquire_lease(
    session: AsyncSession,
    *,
    feed_id: UUID,
    owner: str,
    lease_seconds: int,
) -> bool:
    """尝试取得 feed 抓取租约；调用方负责提交事务。"""
    now = datetime.now(UTC)
    until = now + timedelta(seconds=max(10, lease_seconds))
    result = await session.execute(
        update(RssFeed)
        .where(
            RssFeed.id == feed_id,
            or_(RssFeed.fetch_lease_until.is_(None), RssFeed.fetch_lease_until < now),
        )
        .values(fetch_lease_until=until, fetch_lease_owner=owner)
        .returning(RssFeed.id)
    )
    return result.scalar_one_or_none() is not None


async def release_lease(session: AsyncSession, *, feed_id: UUID, owner: str) -> None:
    """释放自己持有的租约；被接管后不会误清别人的租约。"""
    await session.execute(
        update(RssFeed)
        .where(RssFeed.id == feed_id, RssFeed.fetch_lease_owner == owner)
        .values(fetch_lease_until=None, fetch_lease_owner=None)
    )


async def store_items(
    session: AsyncSession,
    *,
    feed_id: UUID,
    items: Sequence[FeedItem],
) -> int:
    """把解析条目写入 canonical 缓存，返回本批被丢弃的重复条目数。

    同一批里重复的 ``external_id`` 只保留第一条；已存在条目只有内容哈希
    变化时才推进 ``updated_at``，这样每个工作区的增量分发不会反复写同一批
    旧闻。``position`` 保留原始解析顺序，供热榜恢复名次。
    """
    unique: dict[str, tuple[int, FeedItem]] = {}
    duplicates = 0
    for position, item in enumerate(items):
        if item.external_id in unique:
            duplicates += 1
            continue
        unique[item.external_id] = (position, item)
    if not unique:
        return duplicates

    values = [
        {
            "feed_id": feed_id,
            "external_id": item.external_id,
            "title": item.title,
            "summary": item.summary,
            "url": item.url,
            "author": item.author,
            "categories": list(item.categories),
            "published_at": item.published_at,
            "position": position,
            "content_hash": feed_content_hash(item),
        }
        for position, item in unique.values()
    ]
    base = pg_insert(RssFeedItem).values(values)
    stmt = base.on_conflict_do_update(
        index_elements=["feed_id", "external_id"],
        set_={
            "title": base.excluded.title,
            "summary": base.excluded.summary,
            "url": base.excluded.url,
            "author": base.excluded.author,
            "categories": base.excluded.categories,
            "published_at": base.excluded.published_at,
            "position": base.excluded.position,
            "content_hash": base.excluded.content_hash,
            "last_seen_at": func.now(),
            "updated_at": case(
                (
                    RssFeedItem.content_hash.is_distinct_from(base.excluded.content_hash),
                    func.now(),
                ),
                else_=RssFeedItem.updated_at,
            ),
        },
    )
    await session.execute(stmt)
    return duplicates


async def load_items_for_sync(
    session: AsyncSession,
    *,
    source: RssSource,
    limit_initial: int,
    limit_delta: int,
    limit_hot: int = 100,
) -> list[RssFeedItem]:
    """取当前订阅应该分发到工作区的条目。

    - 热榜：每次同步最近一次 200 快照（含名次更新），不能只按内容变化增量；
    - 首次同步（``feed_synced_at IS NULL``）：取最近一次快照的前 N 条；
    - 之后：只取 ``updated_at > feed_synced_at`` 的增量，最多取最新 N 条。
    """
    feed = await session.get(RssFeed, source.feed_id)
    if feed is None:
        return []
    snapshot_anchor = func.coalesce(feed.last_changed_at, feed.created_at)

    if source.feed_kind == "HOT_LIST":
        stmt = (
            select(RssFeedItem)
            .where(
                RssFeedItem.feed_id == source.feed_id,
                RssFeedItem.last_seen_at >= snapshot_anchor,
            )
            .order_by(RssFeedItem.position.asc(), RssFeedItem.id.asc())
            .limit(limit_hot)
        )
        return list((await session.execute(stmt)).scalars().all())

    if source.feed_synced_at is None:
        stmt = (
            select(RssFeedItem)
            .where(
                RssFeedItem.feed_id == source.feed_id,
                RssFeedItem.last_seen_at >= snapshot_anchor,
            )
            .order_by(RssFeedItem.position.asc(), RssFeedItem.id.asc())
            .limit(limit_initial)
        )
        return list((await session.execute(stmt)).scalars().all())

    delta_stmt = (
        select(RssFeedItem)
        .where(
            RssFeedItem.feed_id == source.feed_id,
            RssFeedItem.updated_at > source.feed_synced_at,
        )
        .order_by(RssFeedItem.updated_at.desc(), RssFeedItem.id.desc())
        .limit(limit_delta)
    )
    rows = list((await session.execute(delta_stmt)).scalars().all())
    rows.reverse()
    return rows


def to_feed_item(row: RssFeedItem) -> FeedItem:
    return FeedItem(
        external_id=row.external_id,
        title=row.title,
        summary=row.summary,
        url=row.url,
        published_at=row.published_at,
        author=row.author,
        categories=tuple(row.categories or ()),
    )


async def purge_feed_cache(
    session: AsyncSession,
    *,
    retention_days: int = 30,
    batch_size: int = 1000,
) -> tuple[int, int]:
    """清理长期未再出现的缓存条目与无订阅的孤立 feed。

    分批删除，避免一次大事务触发 statement_timeout；有订阅的 feed 永不删，
    所以任何 ``rss_sources.feed_id`` 都不会被悬空。
    """
    cutoff = datetime.now(UTC) - timedelta(days=max(1, retention_days))
    size = max(1, batch_size)
    removed_items = 0
    while True:
        ids = list(
            (
                await session.execute(
                    select(RssFeedItem.id)
                    .where(RssFeedItem.last_seen_at < cutoff)
                    .order_by(RssFeedItem.last_seen_at.asc())
                    .limit(size)
                )
            )
            .scalars()
            .all()
        )
        if not ids:
            break
        result = await session.execute(
            delete(RssFeedItem)
            .where(RssFeedItem.id.in_(ids))
            .execution_options(synchronize_session=False)
        )
        await session.commit()
        removed_items += int(getattr(result, "rowcount", 0) or 0)
        if len(ids) < size:
            break

    removed_feeds = 0
    while True:
        ids = list(
            (
                await session.execute(
                    select(RssFeed.id)
                    .where(
                        ~select(RssSource.id)
                        .where(RssSource.feed_id == RssFeed.id)
                        .exists(),
                        func.coalesce(RssFeed.last_fetched_at, RssFeed.created_at) < cutoff,
                    )
                    .order_by(
                        func.coalesce(RssFeed.last_fetched_at, RssFeed.created_at).asc()
                    )
                    .limit(size)
                )
            )
            .scalars()
            .all()
        )
        if not ids:
            break
        result = await session.execute(
            delete(RssFeed)
            .where(RssFeed.id.in_(ids))
            .execution_options(synchronize_session=False)
        )
        await session.commit()
        removed_feeds += int(getattr(result, "rowcount", 0) or 0)
        if len(ids) < size:
            break

    return removed_items, removed_feeds

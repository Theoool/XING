"""RSSHub 热榜源：健康探测与预置订阅。

原实现放在 ``rss_service`` 里，与订阅 CRUD、调度与事件入库混在一起。
热榜源是运营侧的薄封装（探测可达性 + 幂等建源），拆成独立模块后
``rss_service`` 只保留订阅/采集服务的主路径。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.core.errors import ApiError
from xing.models.rss import RssSource
from xing.rss import feed_store
from xing.schemas.rss import RssSourceOut


def _now() -> datetime:
    return datetime.now(UTC)


#: 一期只接两个平台。路径来自 RSSHub 路由，实例根地址由 XING_RSSHUB_BASE 提供。
HOT_SOURCE_PRESETS: tuple[dict[str, str], ...] = (
    {
        "key": "zhihu",
        "name": "知乎热榜",
        "platform": "ZHIHU",
        "path": "/zhihu/hot",
    },
    {
        "key": "weibo",
        "name": "微博热搜",
        "platform": "WEIBO",
        "path": "/weibo/search/hot",
    },
)


def rsshub_base() -> str:
    return settings.rsshub_base.strip().rstrip("/")


def hot_source_urls() -> list[dict[str, str]]:
    base = rsshub_base()
    return [{**preset, "url": f"{base}{preset['path']}"} for preset in HOT_SOURCE_PRESETS]


async def probe_feed_url(url: str) -> tuple[bool, int | None, str | None]:
    """探测 feed 是否可用。只读，不入库。"""
    from xing.rss.fetcher import FeedFetchError, fetch_feed

    try:
        fetched = await fetch_feed(url, timeout=min(settings.rss_fetch_timeout_seconds, 10.0))
        return True, fetched.status_code, None
    except FeedFetchError as exc:
        return False, exc.status_code, str(exc)
    except Exception as exc:  # noqa: BLE001 - 探测失败原因要原样回给运营页
        return False, None, str(exc) or type(exc).__name__


async def hot_source_health() -> list[dict[str, Any]]:
    if not rsshub_base():
        return [
            {
                "key": preset["key"],
                "name": preset["name"],
                "platform": preset["platform"],
                "url": "",
                "feed_kind": "HOT_LIST",
                "reachable": None,
                "http_status": None,
                "error": "未配置 XING_RSSHUB_BASE",
            }
            for preset in HOT_SOURCE_PRESETS
        ]
    urls = hot_source_urls()
    probes = await asyncio.gather(*(probe_feed_url(item["url"]) for item in urls))
    return [
        {
            **item,
            "feed_kind": "HOT_LIST",
            "reachable": reachable,
            "http_status": status,
            "error": error,
        }
        for item, (reachable, status, error) in zip(urls, probes, strict=True)
    ]


async def provision_hot_sources(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
) -> dict[str, Any]:
    """创建知乎/微博热榜源。

    不可达的实例不写成 ACTIVE：保存为 PAUSED 并写入 last_error，让运营页
    看见「已配置但实例不通」，而不是让调度器每 10 分钟打一次死地址。
    """
    if not rsshub_base():
        raise ApiError(
            409,
            "RSSHUB_NOT_CONFIGURED",
            "尚未配置 RSSHub 实例。请设置 XING_RSSHUB_BASE 后重试。",
        )
    now = _now()
    created = 0
    failed = 0
    source_rows: list[RssSource] = []
    for item in await hot_source_health():
        url = item["url"]
        existing = (
            await session.execute(
                select(RssSource).where(
                    RssSource.workspace_id == workspace_id,
                    RssSource.url == url,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            # 兼容旧的热榜地址（例如 /zhihu/hotlist）：复用同一平台的旧源，
            # 更新 URL，而不是每次换实例就多一条僵尸源。
            existing = (
                await session.execute(
                    select(RssSource)
                    .where(
                        RssSource.workspace_id == workspace_id,
                        RssSource.source_platform == item["platform"],
                        RssSource.feed_kind == "HOT_LIST",
                    )
                    .order_by(RssSource.created_at.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        reachable = bool(item["reachable"])
        feed = await feed_store.get_or_create_feed(session, url=url)
        if existing is None:
            source = RssSource(
                workspace_id=workspace_id,
                feed_id=feed.id,
                name=item["name"],
                url=url,
                site_url=None,
                category="热榜",
                source_platform=item["platform"],
                feed_kind="HOT_LIST",
                status="ACTIVE" if reachable else "PAUSED",
                fetch_interval_minutes=10,
                include_keywords=[],
                exclude_keywords=[],
                next_run_at=now if reachable else now + timedelta(minutes=10),
                last_error=None if reachable else item["error"],
                created_by=user_id,
            )
            session.add(source)
            created += 1
        else:
            source = existing
            if source.url != url:
                source.url = url
                source.feed_id = feed.id
                source.feed_synced_at = None
                source.etag = None
                source.last_modified = None
                source.feed_title = None
                source.consecutive_failures = 0
                source.auto_paused = False
            source.name = item["name"]
            source.category = "热榜"
            source.source_platform = item["platform"]
            source.feed_kind = "HOT_LIST"
            source.fetch_interval_minutes = 10
            if reachable:
                source.status = "ACTIVE"
                source.auto_paused = False
                source.consecutive_failures = 0
                source.last_error = None
                source.next_run_at = now
            else:
                source.status = "PAUSED"
                source.last_error = item["error"]
        if not reachable:
            failed += 1
        source_rows.append(source)
    await session.commit()
    out: list[RssSourceOut] = []
    for row in source_rows:
        await session.refresh(row)
        out.append(RssSourceOut.model_validate(row, from_attributes=True))
    return {"created": created, "failed": failed, "sources": out}

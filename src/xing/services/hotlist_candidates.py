"""把公共热榜条目适配成发现页候选，并在需要时幂等落进工作区事件表。

热榜是公共数据，hotlist_items 不按 workspace 拆分；发现页候选池按
workspace 读取，所以这里提供一个只读适配层：

- 普通候选展示、热度计算和文本匹配可以直接使用 HotlistCandidateEvent；
- 真正要写 lead_verdicts（有事件外键）或推进调研时，再把它落到当前
  workspace 的 external_events，避免把全量热榜复制到每个租户。

虚拟事件 id 使用 hotlist_items.id。真实落库时会生成新的 workspace
内事件 id，因此调用方必须用返回映射替换 StoryGroup.representative。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, literal_column, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.event import ExternalEvent
from xing.models.hotlist import HotlistItem, HotlistSource
from xing.services import event_embedding


@dataclass(slots=True)
class HotlistCandidateEvent:
    """与 ExternalEvent 字段兼容的只读热榜候选。"""

    id: UUID
    workspace_id: UUID
    source_type: str
    source_kind: str
    external_id: str
    title: str
    summary: str | None
    url: str | None
    source_published_at: datetime | None
    discovered_at: datetime
    raw_payload: dict[str, Any]
    source_platform: str
    feed_kind: str
    heat_rank: int | None
    heat_value: float | None
    rss_source_id: UUID | None = None
    cluster_id: UUID | None = None
    embedding: list[float] | None = None
    full_text: str | None = None


@dataclass(frozen=True, slots=True)
class HotlistCandidateSource:
    """与 RssSource 字段兼容的展示来源。"""

    name: str
    category: str | None
    feed_kind: str = "HOT_LIST"
    source_platform: str = ""


def _event_from_item(
    item: HotlistItem, source: HotlistSource, *, workspace_id: UUID
) -> tuple[HotlistCandidateEvent, HotlistCandidateSource]:
    external_id = f"newsnow:{item.platform}:{item.item_key}"
    event = HotlistCandidateEvent(
        id=item.id,
        workspace_id=workspace_id,
        source_type=source.source_type,
        source_kind=source.source_kind,
        external_id=external_id,
        title=item.title,
        # 热搜通常只有标题和榜位。不要把来源/排名拼进摘要：
        # 模型会把「微博热榜第 1 名」当成原文证据，反而污染判定。
        summary=None,
        url=item.url or None,
        source_published_at=item.published_at,
        discovered_at=item.last_seen_at,
        raw_payload={
            "platform": item.platform,
            "item_key": item.item_key,
            "rank": item.rank,
            "heat": item.heat_text,
        },
        source_platform=f"newsnow:{item.platform}",
        feed_kind="HOT_LIST",
        heat_rank=item.rank,
        heat_value=float(item.heat) if item.heat is not None else None,
    )
    source_view = HotlistCandidateSource(
        name=f"{source.name}热榜",
        category=source.category,
        source_platform=f"newsnow:{source.platform}",
    )
    return event, source_view


async def build_hotlist_candidates(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    cutoff: datetime,
    limit: int = 1000,
) -> list[tuple[HotlistCandidateEvent, HotlistCandidateSource]]:
    """读取当前仍然有效的公共热榜，转成候选事件。

    只取启用源、最近 48 小时内出现过的当前榜单条目，每个平台最多看前 50 名。
    上限 1000 足够覆盖当前所有平台（通常 10~15 个平台 × 30 条）。
    """
    rows = (
        await session.execute(
            select(HotlistItem, HotlistSource)
            .join(HotlistSource, HotlistSource.platform == HotlistItem.platform)
            .where(
                HotlistSource.enabled.is_(True),
                HotlistItem.last_seen_at >= cutoff,
                HotlistItem.rank <= 50,
                HotlistItem.url.isnot(None),
                HotlistItem.url != "",
            )
            .order_by(HotlistSource.sort_order, HotlistItem.platform, HotlistItem.rank)
            .limit(limit)
        )
    ).all()
    return [
        _event_from_item(item, source, workspace_id=workspace_id)
        for item, source in rows
    ]


async def materialize_hotlist_events(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    events: Iterable[Any],
    commit: bool = True,
) -> dict[UUID, ExternalEvent]:
    """把虚拟热榜候选幂等写入当前工作区，返回 虚拟 id -> 真实事件。"""
    hot_events = [
        event
        for event in events
        if isinstance(event, HotlistCandidateEvent)
        and event.workspace_id == workspace_id
    ]
    if not hot_events:
        return {}

    by_external_id = {event.external_id: event for event in hot_events}
    values = [
        {
            "workspace_id": workspace_id,
            "source_type": event.source_type,
            "source_kind": event.source_kind,
            "external_id": event.external_id,
            "title": event.title,
            "summary": event.summary,
            "url": event.url,
            "source_published_at": event.source_published_at,
            "discovered_at": event.discovered_at,
            "raw_payload": event.raw_payload,
            "source_platform": event.source_platform,
            "feed_kind": event.feed_kind,
            "heat_rank": event.heat_rank,
            "heat_value": event.heat_value,
        }
        for event in by_external_id.values()
    ]
    base = pg_insert(ExternalEvent).values(values)
    stmt: Any = base.on_conflict_do_update(
        index_elements=[
            ExternalEvent.workspace_id,
            ExternalEvent.source_type,
            ExternalEvent.external_id,
        ],
        set_={
            "title": base.excluded.title,
            "summary": func.coalesce(ExternalEvent.summary, base.excluded.summary),
            "url": func.coalesce(base.excluded.url, ExternalEvent.url),
            "source_published_at": func.coalesce(
                base.excluded.source_published_at, ExternalEvent.source_published_at
            ),
            # 曾经调研过的旧条目重新上榜时，刷新到当前榜单时间，否则它会被
            # 48 小时窗口永久挡住，下一次还会再被当成虚拟候选重复适配。
            "discovered_at": func.greatest(
                ExternalEvent.discovered_at, base.excluded.discovered_at
            ),
            "raw_payload": func.coalesce(base.excluded.raw_payload, ExternalEvent.raw_payload),
            "source_kind": func.coalesce(base.excluded.source_kind, ExternalEvent.source_kind),
            "source_platform": func.coalesce(
                base.excluded.source_platform, ExternalEvent.source_platform
            ),
            "feed_kind": func.coalesce(base.excluded.feed_kind, ExternalEvent.feed_kind),
            "heat_rank": func.coalesce(base.excluded.heat_rank, ExternalEvent.heat_rank),
            "heat_value": func.coalesce(base.excluded.heat_value, ExternalEvent.heat_value),
        },
    ).returning(ExternalEvent, literal_column("xmax = 0").label("inserted"))
    rows = (await session.execute(stmt)).all()

    inserted_rows = [
        (event.id, event.title, event.summary)
        for event, inserted in rows
        if bool(inserted)
    ]
    if inserted_rows:
        await event_embedding.embed_rows(
            session, workspace_id=workspace_id, rows=inserted_rows
        )

    mapping: dict[UUID, ExternalEvent] = {}
    for event, _inserted in rows:
        candidate = by_external_id.get(event.external_id)
        if candidate is not None:
            mapping[candidate.id] = event
    if commit:
        await session.commit()
    return mapping


async def resolve_hotlist_event(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    event_id: UUID,
) -> ExternalEvent | None:
    """解析调研种子：真实事件直接复用；热榜虚拟 id 则先落库。"""
    existing = await session.get(ExternalEvent, event_id)
    if existing is not None and existing.workspace_id == workspace_id:
        return existing

    item = await session.get(HotlistItem, event_id)
    if item is None:
        return None
    source = await session.get(HotlistSource, item.platform)
    if source is None:
        return None

    candidate, _source_view = _event_from_item(item, source, workspace_id=workspace_id)
    mapping = await materialize_hotlist_events(
        session, workspace_id=workspace_id, events=[candidate]
    )
    return mapping.get(candidate.id)


__all__ = [
    "HotlistCandidateEvent",
    "HotlistCandidateSource",
    "build_hotlist_candidates",
    "materialize_hotlist_events",
    "resolve_hotlist_event",
]

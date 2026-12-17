"""推荐位曝光/点击埋点（append-only，按天去重）。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.recommendation import RecommendationEvent
from xing.schemas.creative import RecommendationOut

_TZ = ZoneInfo("Asia/Shanghai")
_KIND_IMPRESSION = "IMPRESSION"
_KIND_CLICK = "CLICK"
_SOURCES = {"ASSET", "MATCH", "HOT"}


def _day_key(stamp: datetime) -> str:
    return stamp.astimezone(_TZ).date().isoformat()


def impression_key(day: str, source: str, item_id: str) -> str:
    return f"imp:{day}:{source}:{item_id}"


def click_key(day: str, source: str, item_id: str) -> str:
    return f"click:{day}:{source}:{item_id}"


def _as_uuid(value: str | None) -> UUID | None:
    if not value:
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


async def record_impressions(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    items: Sequence[RecommendationOut],
    now: datetime | None = None,
) -> int:
    """记录本轮推荐列表的曝光；同一自然日重复返回同一候选只记一次。

    返回实际新插入行数。调用方负责 commit；失败由调用方吞掉，不影响推荐展示。
    """
    if not items:
        return 0
    stamp = now or datetime.now(UTC)
    day = _day_key(stamp)
    values: list[dict[str, object]] = []
    seen: set[str] = set()
    for rank, item in enumerate(items, start=1):
        key = impression_key(day, item.source, item.id)
        if key in seen:
            continue
        seen.add(key)
        values.append(
            {
                "workspace_id": workspace_id,
                "kind": _KIND_IMPRESSION,
                "source": item.source,
                "item_key": item.id,
                "event_id": _as_uuid(item.event_id),
                "rank": rank,
                "score": item.score,
                "created_at": stamp,
                "dedupe_key": key,
            }
        )
    if not values:
        return 0
    result = await session.execute(
        pg_insert(RecommendationEvent)
        .values(values)
        .on_conflict_do_nothing(index_elements=["workspace_id", "dedupe_key"])
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def record_click(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    source: str,
    item_id: str,
    event_id: str | None = None,
    now: datetime | None = None,
) -> bool:
    """记录一次点击；同一天同一候选只记一次。返回是否新插入。"""
    if source not in _SOURCES or not item_id:
        return False
    stamp = now or datetime.now(UTC)
    day = _day_key(stamp)
    inserted = await session.scalar(
        pg_insert(RecommendationEvent)
        .values(
            workspace_id=workspace_id,
            kind=_KIND_CLICK,
            source=source,
            item_key=item_id,
            event_id=_as_uuid(event_id),
            created_at=stamp,
            dedupe_key=click_key(day, source, item_id),
        )
        .on_conflict_do_nothing(
            index_elements=["workspace_id", "dedupe_key"]
        )
        .returning(RecommendationEvent.id)
    )
    return inserted is not None


async def counts(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    start: datetime,
    end: datetime,
) -> dict[str, int]:
    """窗口内按 kind 计数（给质量看板与评测脚本用）。"""
    rows = (
        await session.execute(
            select(RecommendationEvent.kind, func.count())
            .where(
                RecommendationEvent.workspace_id == workspace_id,
                RecommendationEvent.created_at >= start,
                RecommendationEvent.created_at < end,
            )
            .group_by(RecommendationEvent.kind)
        )
    ).all()
    return {str(kind): int(count) for kind, count in rows}


def ctr(impressions: int, clicks: int) -> float | None:
    return round(clicks / impressions, 4) if impressions > 0 else None

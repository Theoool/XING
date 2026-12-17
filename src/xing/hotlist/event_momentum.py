"""把热榜条目的势头带到事件层。

``hotlist_snapshots`` 里已经有「1 小时前的名次」，但只在榜单接口展示时价值
有限：线索的 ``heat`` 和选题的 ``trend_score`` 仍只看「此刻」——一条 1 小时内
从第 30 名冲到第 3 名的话题，和一条一直挂第 3 名的话题拿到相同的分量。

这里从事件溯源回 ``(platform, item_key)``：热榜调研入库时
``external_id`` 是 ``newsnow:{platform}:{item_key}``；读 ``hotlist_snapshots``
里最新与 1 小时前的两轮快照算势头。没有热榜来源、或没有参照快照时返回空，
不拿中性值假装有数据。

掉出当前榜的条目按「排在榜尾之后」处理：势头低于中性，而不是被当成新上榜。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.hotlist.momentum import Momentum, compute_momentum
from xing.models.event import ExternalEvent
from xing.models.hotlist import HotlistSnapshot

_NEWSNOW_EXTERNAL_ID = re.compile(r"^newsnow:([^:]+):(.+)$")
_WINDOW = timedelta(hours=1)


def parse_hotlist_origin(event: ExternalEvent) -> tuple[str, str] | None:
    """事件的 ``(platform, item_key)``；不是热榜来源返回 ``None``。"""
    external_id = getattr(event, "external_id", None) or ""
    match = _NEWSNOW_EXTERNAL_ID.match(external_id)
    if match:
        return match.group(1), match.group(2)
    payload = getattr(event, "raw_payload", None)
    if isinstance(payload, dict):
        platform = payload.get("platform")
        key = payload.get("item_key")
        if isinstance(platform, str) and platform and isinstance(key, str) and key:
            return platform, key
    return None


def blend_trend(freshness: float, momentum: float | None) -> float:
    """选题趋势分：有势头数据时与新鲜度各占一半，没有就只用新鲜度。"""
    if momentum is None:
        return round(max(0.0, min(1.0, freshness)), 4)
    return round(max(0.0, min(1.0, 0.5 * freshness + 0.5 * momentum)), 4)


async def _snapshot_window(
    session: AsyncSession, platform: str
) -> tuple[datetime, datetime] | None:
    latest = await session.scalar(
        select(func.max(HotlistSnapshot.captured_at)).where(
            HotlistSnapshot.platform == platform
        )
    )
    if latest is None:
        return None
    ref = await session.scalar(
        select(func.max(HotlistSnapshot.captured_at)).where(
            HotlistSnapshot.platform == platform,
            HotlistSnapshot.captured_at <= latest - _WINDOW,
        )
    )
    if ref is None:
        return None
    return latest, ref


async def load_event_momentum(
    session: AsyncSession, events: Sequence[ExternalEvent]
) -> dict[UUID, Momentum]:
    """按事件批量算热榜势头；只对能从 ``newsnow:`` 溯源的事件返回条目。"""
    wanted: dict[str, dict[str, UUID]] = {}
    for event in events:
        origin = parse_hotlist_origin(event)
        if origin is None:
            continue
        platform, item_key = origin
        wanted.setdefault(platform, {}).setdefault(item_key, event.id)

    result: dict[UUID, Momentum] = {}
    for platform, keys in wanted.items():
        window = await _snapshot_window(session, platform)
        if window is None:
            continue
        latest_at, ref_at = window
        rows = (
            await session.execute(
                select(
                    HotlistSnapshot.item_key,
                    HotlistSnapshot.captured_at,
                    HotlistSnapshot.rank,
                    HotlistSnapshot.heat,
                ).where(
                    HotlistSnapshot.platform == platform,
                    HotlistSnapshot.captured_at.in_((latest_at, ref_at)),
                )
            )
        ).all()
        latest: dict[str, tuple[int, int | None]] = {}
        previous: dict[str, tuple[int, int | None]] = {}
        for key, captured_at, rank, heat in rows:
            bucket = latest if captured_at == latest_at else previous
            bucket[key] = (rank, heat)

        board_size = max((rank for rank, _ in latest.values()), default=0)
        for item_key, event_id in keys.items():
            current = latest.get(item_key)
            before = previous.get(item_key)
            if current is None and before is None:
                continue
            if current is None:
                # 已掉出当前榜：排在榜尾之后，势头低于中性。
                rank = board_size + 1
                heat = before[1] if before is not None else None
            else:
                rank, heat = current
            ref_rank, ref_heat = before if before is not None else (None, None)
            result[event_id] = compute_momentum(
                rank=rank,
                heat=heat,
                ref_rank=ref_rank,
                ref_heat=ref_heat,
                ref_captured_at=ref_at,
            )
    return result


__all__ = ["blend_trend", "load_event_momentum", "parse_hotlist_origin"]

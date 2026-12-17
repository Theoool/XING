"""非热榜故事的多源覆盖势头（0~1，0.5 持平）。

热榜来源有 ``hotlist_snapshots`` 的名次 / 热度时序；RSS、新闻、社媒没有。但同一故事
在同一窗口里「有多少个不同来源在报、是刚在扩散还是已经安静」本身就是趋势信号：
一条 6 小时内被 3 个源报道的新闻，和一条 18 小时前被 3 个源报道的旧闻，
新鲜度只差一点，扩散势头差很多。

不引入新表：事件行在读取时归并成 ``StoryGroup``，成员各自带 ``discovered_at`` /
``source_published_at``，足以算时间分布。公式是 Beta(2,2) 平滑后的「近期来源占比」：

    (recent + 2) / (recent + prior + 4)

* ``recent``：最近 6 小时内的不同来源数；
* ``prior``：6~24 小时内的不同来源数；
* 少于 2 个成员返回 None —— 单个来源谈不上「跨来源扩散」，不能拿它当趋势。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

RECENT_WINDOW = timedelta(hours=6)
PRIOR_WINDOW = timedelta(hours=24)
_PRIOR_STRENGTH = 2.0


def _published_at(event: Any) -> datetime | None:
    stamp = getattr(event, "source_published_at", None) or getattr(event, "discovered_at", None)
    if stamp is None:
        return None
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=UTC)
    return stamp


def _source_key(event: Any) -> str:
    """与 ``lead_service.build_groups`` 的来源计数同一口径：RSS 源 id，否则事件自身 id。"""
    source_id = getattr(event, "rss_source_id", None)
    if source_id is not None:
        return str(source_id)
    event_id = getattr(event, "id", None)
    return str(event_id) if event_id is not None else str(id(event))


def coverage_momentum(
    members: Sequence[Any], *, now: datetime | None = None
) -> float | None:
    """同故事成员的时间分布 → 0~1 势头；成员少于 2 个或都在 24 小时外返回 None。"""
    if len(members) < 2:
        return None
    now = now or datetime.now(UTC)
    recent: set[str] = set()
    prior: set[str] = set()
    for event in members:
        stamp = _published_at(event)
        if stamp is None:
            continue
        age = now - stamp
        if age <= RECENT_WINDOW:
            recent.add(_source_key(event))
        elif age <= PRIOR_WINDOW:
            prior.add(_source_key(event))
    if not recent and not prior:
        return None
    score = (len(recent) + _PRIOR_STRENGTH) / (
        len(recent) + len(prior) + 2 * _PRIOR_STRENGTH
    )
    return round(max(0.0, min(1.0, score)), 4)


__all__ = ["coverage_momentum"]

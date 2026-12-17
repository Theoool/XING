"""热榜势头：用历史快照回答「这条是在涨还是在退」。

旧的热榜只有「此刻的名次」，``prev_rank`` 也只是相邻两轮的差：
一次采集间隔 15 分钟，名次蹦一下并不能说明什么，更算不出「一小时内
从第 20 冲到第 3」这种真正值得追的趋势。所以采集时同时把每轮快照写进
``hotlist_snapshots``，读取时按 1 小时前的参照快照算：

* ``rank_change``  上涨为正（参照名次 - 当前名次）
* ``heat_change``  热度增长率（小数，0.25 = +25%）
* ``new_in_window`` 参照快照里还没有这条，即 1 小时内新上榜

``score`` 以 0.5 为「持平」：排名上升 10 位或热度翻倍才接近满分。新上榜
本身加 0.15，因为「刚上桌」往往意味着还在扩散。没有参照快照（第一次采集 /
源刚恢复）时返回中性 0.5，而不是假装在涨。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Momentum:
    #: 0~1，0.5 = 持平。
    score: float
    #: 参照名次 - 当前名次；正数 = 上升。没有参照为空。
    rank_change: int | None = None
    #: 热度增长率；任一热度缺失为空。
    heat_change: float | None = None
    #: 1 小时窗口内新上榜。
    new_in_window: bool = False
    #: 用来对比的参照快照时间。
    ref_captured_at: datetime | None = None


#: 排名每变化这么多位视为满格动量。
_RANK_FULL_SCALE = 10.0
#: 新上榜的额外加成，但仍截断在 0~1。
_NEW_BONUS = 0.15


def _clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def compute_momentum(
    *,
    rank: int,
    heat: int | None,
    ref_rank: int | None,
    ref_heat: int | None,
    ref_captured_at: datetime | None,
) -> Momentum:
    """单条热榜条目的势头。纯函数，方便离线回测与单测。"""
    if ref_captured_at is None:
        return Momentum(score=0.5)

    new_in_window = ref_rank is None
    rank_change = None if ref_rank is None else ref_rank - rank

    heat_change: float | None = None
    if heat is not None and ref_heat:
        heat_change = round((heat - ref_heat) / ref_heat, 4)

    rank_signal = 0.0 if rank_change is None else _clamp(rank_change / _RANK_FULL_SCALE)
    heat_signal = 0.0 if heat_change is None else _clamp(heat_change)

    if rank_change is not None and heat_change is not None:
        signal = 0.60 * rank_signal + 0.40 * heat_signal
    elif rank_change is not None:
        signal = rank_signal
    else:
        signal = heat_signal

    score = 0.5 + 0.5 * signal + (_NEW_BONUS if new_in_window else 0.0)
    return Momentum(
        score=round(max(0.0, min(1.0, score)), 4),
        rank_change=rank_change,
        heat_change=heat_change,
        new_in_window=new_in_window,
        ref_captured_at=ref_captured_at,
    )

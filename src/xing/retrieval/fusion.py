"""倒数排名融合（RRF）的定义。

**为什么是 RRF 而不是加权分数。** 向量那一路给的是余弦距离（0~1，越小越近），
全文那一路给的是 ``ts_rank_cd``（无量纲，量级随查询词数变化）。两者没有共同
刻度，任何「0.7×向量 + 0.3×关键词」的权重都是编出来的，换一个语料就得重调。
RRF 只用**名次**，两个榜单的名次是同一种东西，所以不需要归一化，也没有可以
调错的权重。

    score(d) = Σ_臂 1 / (k + rank_臂(d))

``k=60`` 是原论文的经验值：它把「第 1 名与第 2 名」的差距压得比线性小，让
「两个臂都排中游」的块能赢过「一个臂第 1、另一个没出现」的块。这正是混合
检索想要的 —— 两路都认为相关，比单路极端更可信。

## 这个模块与 SQL 的分工

生产路径是一条 SQL（``retrieval/service.py``）：一次往返、数据库内排序，
40+40 条候选不需要搬到 Python 里再加。

那为什么还要在这里写一遍 Python 实现？**因为它是 SQL 的规格说明。** 两条
路径算出来的分数必须逐条相等，``tests/test_retrieval.py`` 里有一个用例拿同一
组输入跑两边对拍 —— 它拦的是「SQL 里的 ``k`` 写成 60 但 Python 里改了 100」
「某一臂漏了 ``UNION ALL`` 写成 ``UNION``」这类只有对拍才能发现的错误。
没有这个函数，SQL 的正确性就只能靠读。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal
from uuid import UUID

#: 命中路径。定义成 ``Literal`` 而不是普通 ``str``，是为了让 mypy 能在这里
#: 拦住「往 SearchHit 里塞了一个拼错的路径」—— 这个字段是给用户看排错用的，
#: 拼错了不会有异常，只会让「只有向量命中」永远显示不出来。
HitPath = Literal["VEC", "FTS", "BOTH"]

#: 向量臂。
VEC: Final[HitPath] = "VEC"
#: 全文臂。
FTS: Final[HitPath] = "FTS"
#: 两臂都命中。
BOTH: Final[HitPath] = "BOTH"

#: RRF 的平滑常数。见模块注释。
RRF_K = 60


@dataclass(frozen=True, slots=True)
class Fused:
    """融合后的一条。「怎么被找到的」是结果的一部分，要返回给调用方看。"""

    id: UUID
    score: float
    hit_path: HitPath


def rrf_score(rank: int, *, k: int = RRF_K) -> float:
    """单臂单条的贡献。``rank`` 从 1 起，与 SQL 的 ``row_number()`` 对齐。

    rank 从 1 而不是 0，不是风格问题：它决定了第 1 名拿到 ``1/61`` 还是
    ``1/60``。SQL 那边是 ``row_number()``（必然从 1 起），所以这里必须一样，
    否则对拍会永远差一个常数项。
    """
    if rank < 1:
        raise ValueError(f"rank 从 1 起，收到 {rank}")
    return 1.0 / (k + rank)


def fuse(
    arms: Mapping[str, Sequence[UUID]],
    *,
    k: int = RRF_K,
    min_score: float | None = None,
) -> list[Fused]:
    """把若干条已排好序的 id 列表融合成一个榜单。

    ``arms`` 的键是 ``VEC`` / ``FTS``；值是**已按相关性降序排好**的 id，
    名次即下标 + 1。缺失的臂直接不给键，与给一个空列表等价。

    排序是 ``score DESC, id ASC``：同分时用 id 兜底，保证「同输入同输出」。
    没有这个次级键，同分条目的先后取决于字典插入顺序，测试会随机红。
    """
    totals: dict[UUID, float] = {}
    paths: dict[UUID, set[HitPath]] = {}
    for name, ids in arms.items():
        if name not in (VEC, FTS):
            raise ValueError(f"未知的臂 {name!r}，只接受 {VEC} / {FTS}")
        for rank, chunk_id in enumerate(ids, start=1):
            totals[chunk_id] = totals.get(chunk_id, 0.0) + rrf_score(rank, k=k)
            paths.setdefault(chunk_id, set()).add(name)

    fused = [
        Fused(
            id=chunk_id,
            score=score,
            hit_path=BOTH if len(paths[chunk_id]) == 2 else next(iter(paths[chunk_id])),
        )
        for chunk_id, score in totals.items()
        if min_score is None or score >= min_score
    ]
    fused.sort(key=lambda item: (-item.score, str(item.id)))
    return fused


__all__ = ["BOTH", "FTS", "RRF_K", "VEC", "Fused", "fuse", "rrf_score"]

"""内容缺口：竞品在问、我还没答的问题（纯函数）。

## 判定三步（全部确定性、可解释）

1. **候选** = 竞品评论抽出的受众问题（``source_ref.owner == "competitor"``）且还 ``OPEN``；
2. **覆盖集** = 「我的」问题：``owner`` 不是 competitor（自己的号 / 手动录入）→ 我知道
   这个问题；或者任何 ``status == "ANSWERED"`` 的问题 → 我已经答过；
3. 候选与覆盖集里最像的一条相似度 ≥ 阈值 → 已被覆盖；否则 → **缺口**。

## 相似度为什么用字符二元组 Jaccard

和 ``recommendation_service.title_similarity`` 同一口径：中文短句上够稳、零依赖、
不需要为了比对再调一次 embedding。换词能命中（「为什么我照着做没效果」≈
「为什么照着做没效果」），同主题但不同问题不会（「怎么才能接到广告」vs
「广告报价怎么定」）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

#: 归一化文本的字符二元组 Jaccard ≥ 它 → 视为「同一个问题」。
SIMILARITY_THRESHOLD = 0.62

#: 去掉空白与标点（中英文），只留字词本身。
_STRIP = re.compile(r"[\s\W_]+", re.UNICODE)


def normalize(text: str) -> str:
    return _STRIP.sub("", text).lower()


def bigrams(text: str) -> set[str]:
    norm = normalize(text)
    if len(norm) < 2:
        return {norm} if norm else set()
    return {norm[i : i + 2] for i in range(len(norm) - 1)}


def similarity(left: str, right: str) -> float:
    """字符二元组 Jaccard（0–1）。空文本 → 0.0。"""
    a, b = bigrams(left), bigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def owner_of(source_ref: Mapping[str, Any] | None) -> str | None:
    """从 ``source_ref`` 里读 owner：``self`` / ``competitor`` / ``None``（未标）。"""
    if not isinstance(source_ref, Mapping):
        return None
    value = source_ref.get("owner")
    return value if isinstance(value, str) and value else None


def coverage_similarity(text: str, coverage: Sequence[str]) -> float:
    """与覆盖集里最像的一条的相似度；覆盖集为空 → 0.0。"""
    return max((similarity(text, other) for other in coverage), default=0.0)


def is_gap(text: str, coverage: Sequence[str], *, threshold: float = SIMILARITY_THRESHOLD) -> bool:
    return coverage_similarity(text, coverage) < threshold


__all__ = [
    "SIMILARITY_THRESHOLD",
    "bigrams",
    "coverage_similarity",
    "is_gap",
    "normalize",
    "owner_of",
    "similarity",
]

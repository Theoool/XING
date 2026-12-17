"""推荐排序的离线评测与漏斗口径（纯函数，不碰数据库）。

推荐链路改过权重、去重、MMR 之后，最容易回到「凭感觉调参」：改一个数，
刷新页面看着顺眼就算变好。这里先把「怎么算好坏」固定下来：

* **标签来自真实去向**，不另造金标：用户对线索的处置就是相关性等级
  ``TOPIC=3 / RESEARCHING=2 / SAVED=1 / IGNORED=0``，未处理（``NEW``）按 0 分
  计但单独统计，避免把「还没看」和「看了不要」混为一谈。
* **指标**：``precision@k`` / ``recall@k`` / ``nDCG@k`` / ``MRR``，
  对空集返回 ``None`` 而不是 0 —— 没有标签时分数没有意义。
* **漏斗**：采纳率 = 采纳 / (采纳 + 忽略)，未处理单独看积压。

数据库读取放在 ``scripts/eval/eval_recommendations.py``，这里只做算术，
方便单测和以后别的入口复用。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

#: 线索状态 → 分级相关度。TOPIC 是最强正例，IGNORED 是明确负例，NEW 未处理按 0 分。
STATUS_GRADE: dict[str, float] = {
    "TOPIC": 3.0,
    "RESEARCHING": 2.0,
    "SAVED": 1.0,
    "IGNORED": 0.0,
}

#: 计入「采纳」的状态。忽略单独计，未处理（NEW）不进采纳/忽略分母。
ADOPTED_STATUSES: tuple[str, ...] = ("TOPIC", "RESEARCHING", "SAVED")


def grade_for_status(status: str | None) -> float | None:
    """状态 → 相关度等级；未知状态（含 None）没有标签，返回 None。"""
    if status is None:
        return None
    return STATUS_GRADE.get(status)


def precision_at_k(ranked_ids: Sequence[str], relevant_ids: set[str], k: int) -> float | None:
    """前 k 条里相关项占比。分母取实际返回条数，列表短于 k 时不被无端拉低。"""
    if k <= 0 or not ranked_ids:
        return None
    top = ranked_ids[:k]
    hits = sum(1 for item_id in top if item_id in relevant_ids)
    return round(hits / len(top), 4)


def recall_at_k(ranked_ids: Sequence[str], relevant_ids: set[str], k: int) -> float | None:
    """相关项被前 k 条召回的比例；没有相关项时没有意义，返回 None。"""
    if k <= 0 or not relevant_ids:
        return None
    hits = sum(1 for item_id in ranked_ids[:k] if item_id in relevant_ids)
    return round(hits / len(relevant_ids), 4)


def dcg_at_k(relevances: Sequence[float], k: int) -> float:
    """折损累计增益：2^rel - 1 除以 log2(位次 + 1)。"""
    total = 0.0
    for index, relevance in enumerate(relevances[:k]):
        if relevance <= 0:
            continue
        total += (2.0**relevance - 1.0) / math.log2(index + 2)
    return total


def ndcg_at_k(
    ranked_ids: Sequence[str], relevance: Mapping[str, float], k: int
) -> float | None:
    """按分级相关度算 nDCG@k；理想排序取同一标签集降序。"""
    if k <= 0 or not relevance:
        return None
    gains = [float(relevance.get(item_id, 0.0)) for item_id in ranked_ids[:k]]
    ideal = sorted(relevance.values(), reverse=True)[:k]
    ideal_dcg = dcg_at_k(ideal, k)
    if ideal_dcg <= 0:
        return None
    return round(dcg_at_k(gains, k) / ideal_dcg, 4)


def mrr(ranked_ids: Sequence[str], relevant_ids: set[str]) -> float | None:
    """第一个相关项的倒数位次；没有相关项返回 None，找不到返回 0。"""
    if not relevant_ids:
        return None
    for index, item_id in enumerate(ranked_ids, start=1):
        if item_id in relevant_ids:
            return round(1.0 / index, 4)
    return 0.0


def evaluate_ranking(
    ranked_ids: Sequence[str],
    relevance: Mapping[str, float],
    *,
    k_values: Sequence[int] = (3, 5, 10),
) -> dict[str, Any]:
    """一次算齐排序指标。``relevance`` 可用 ``grade_for_status`` 构造。"""
    relevant_ids = {
        item_id for item_id, grade in relevance.items() if grade is not None and grade > 0
    }
    report: dict[str, Any] = {
        "ranked": len(ranked_ids),
        "labeled": len(relevance),
        "relevant": len(relevant_ids),
        "mrr": mrr(ranked_ids, relevant_ids),
    }
    for k in k_values:
        report[f"precision@{k}"] = precision_at_k(ranked_ids, relevant_ids, k)
        report[f"recall@{k}"] = recall_at_k(ranked_ids, relevant_ids, k)
        report[f"ndcg@{k}"] = ndcg_at_k(ranked_ids, relevance, k)
    return report


def funnel_rates(status_counts: Mapping[str, int]) -> dict[str, Any]:
    """把线索状态计数换算成采纳 / 忽略 / 积压三项口径。"""
    counts = {str(key): int(value) for key, value in status_counts.items()}
    total = sum(counts.values())
    adopted = sum(counts.get(status, 0) for status in ADOPTED_STATUSES)
    ignored = counts.get("IGNORED", 0)
    pending = counts.get("NEW", 0)
    decided = adopted + ignored
    return {
        "total": total,
        "adopted": adopted,
        "ignored": ignored,
        "pending": pending,
        "decided": decided,
        "topic": counts.get("TOPIC", 0),
        "adoption_rate": round(adopted / decided, 4) if decided else None,
        "ignore_rate": round(ignored / decided, 4) if decided else None,
        "pending_rate": round(pending / total, 4) if total else None,
    }

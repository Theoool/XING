"""语料级 AI 腔体检：slop 分、段落节律、结构同质化。

零费用、纯函数（只用 ``slop.scan`` / ``measure.analyze`` / ``shape``）。
用途：换提示词、换模型前后各跑一份，比较「AI 腔」有没有真的降下来 ——
而不是只看某一篇读起来顺不顺眼。

    report = corpus_report(texts)
    report["slop"]["medium_or_high_share"]   # 中/高 AI 腔占比（越低越好）
    report["shape"]["mean_similarity"]       # 篇与篇有多像同一个模子（越低越好）
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from itertools import combinations
from typing import Any

from xing.style import measure, shape, slop

#: 结构两两比较的样本上限：O(n^2)，太多篇时等距抽样。
MAX_SHAPE_SAMPLES = 30

#: 与 slop.scan 的 MEDIUM / HIGH 分界一致。
SLOP_MEDIUM = 12
SLOP_HIGH = 30


def _quantile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * q)))
    return round(ordered[index], 3)


def _median(values: Sequence[float]) -> float:
    return _quantile(values, 0.5)


def corpus_report(texts: Sequence[str]) -> dict[str, Any]:
    """一份可 JSON 序列化的语料报告。"""
    bodies = [str(item).strip() for item in texts if str(item or "").strip()]
    if not bodies:
        return {
            "count": 0,
            "slop": {"mean": 0.0, "median": 0.0, "p90": 0.0, "medium_or_high_share": 0.0},
            "rhythm": {},
            "shape": {"mean_similarity": 0.0, "p90_similarity": 0.0, "pairs": 0},
            "top_hits": [],
        }

    scans = [slop.scan(body) for body in bodies]
    scores = [float(item["score"]) for item in scans]
    fingerprints = [measure.analyze(body) for body in bodies]

    hit_counts: Counter[str] = Counter()
    for item in scans:
        for hit in item.get("hits") or []:
            pattern = str(hit.get("pattern") or "")
            if pattern:
                hit_counts[pattern] += int(hit.get("count") or 0)

    shape_scores: list[float] = []
    worst_pair: dict[str, Any] = {}
    sample = list(range(len(bodies)))
    if len(sample) > MAX_SHAPE_SAMPLES:
        step = (len(sample) - 1) / (MAX_SHAPE_SAMPLES - 1)
        sample = [round(index * step) for index in range(MAX_SHAPE_SAMPLES)]
    signatures = {index: shape.signature(bodies[index]) for index in sample}
    for left, right in combinations(sample, 2):
        value = shape.similarity(signatures[left], signatures[right])
        shape_scores.append(value)
        if not worst_pair or value > float(worst_pair.get("score") or 0.0):
            worst_pair = {"left": left, "right": right, "score": value}

    medium_or_high = sum(1 for score in scores if score >= SLOP_MEDIUM)
    high = sum(1 for score in scores if score >= SLOP_HIGH)
    return {
        "count": len(bodies),
        "slop": {
            "mean": round(sum(scores) / len(scores), 3),
            "median": _median(scores),
            "p90": _quantile(scores, 0.9),
            "medium_or_high_share": round(medium_or_high / len(scores), 3),
            "high_share": round(high / len(scores), 3),
        },
        "rhythm": {
            "sentence_mean": _median(
                [float((fp.get("sentence") or {}).get("mean") or 0) for fp in fingerprints]
            ),
            "paragraph_mean": _median(
                [float((fp.get("paragraph") or {}).get("mean_chars") or 0) for fp in fingerprints]
            ),
            "short_sentence_share": _median(
                [float((fp.get("sentence") or {}).get("short_share") or 0) for fp in fingerprints]
            ),
            "contrast_rate": _median(
                [float((fp.get("rhetoric") or {}).get("contrast") or 0) for fp in fingerprints]
            ),
        },
        "shape": {
            "mean_similarity": (
                round(sum(shape_scores) / len(shape_scores), 4) if shape_scores else 0.0
            ),
            "p90_similarity": _quantile(shape_scores, 0.9),
            "pairs": len(shape_scores),
            "worst_pair": worst_pair,
        },
        "top_hits": [
            {"pattern": pattern, "count": count}
            for pattern, count in hit_counts.most_common(12)
        ],
    }



#: 越低越好的三项指标（用于前后对比的 verdict）。
_LOWER_IS_BETTER = (
    ("slop_mean", ("slop", "mean")),
    ("slop_medium_or_high_share", ("slop", "medium_or_high_share")),
    ("shape_mean_similarity", ("shape", "mean_similarity")),
)


def _pick(report: dict[str, Any], path: tuple[str, ...]) -> float:
    value: Any = report
    for key in path:
        value = (value or {}).get(key) if isinstance(value, dict) else None
    return float(value or 0.0)


def compare_reports(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """两份 ``corpus_report`` 的前后对比。

    verdict 只看三项「越低越好」的指标（slop 均值、中/高占比、结构相似度均值），
    其余指标（段长、句长等）只给 delta 不下结论 —— 它们没有好坏方向。
    """
    deltas: dict[str, Any] = {}
    improved: list[str] = []
    regressed: list[str] = []
    for name, path in _LOWER_IS_BETTER:
        left = _pick(before, path)
        right = _pick(after, path)
        delta = round(right - left, 4)
        deltas[name] = {"before": left, "after": right, "delta": delta}
        if delta < -0.005:
            improved.append(name)
        elif delta > 0.005:
            regressed.append(name)
    if improved and not regressed:
        verdict = "IMPROVED"
    elif regressed and not improved:
        verdict = "REGRESSED"
    elif improved and regressed:
        verdict = "MIXED"
    else:
        verdict = "UNCHANGED"
    return {
        "verdict": verdict,
        "improved": improved,
        "regressed": regressed,
        "deltas": deltas,
        "counts": {"before": int(before.get("count") or 0), "after": int(after.get("count") or 0)},
    }

__all__ = [
    "MAX_SHAPE_SAMPLES",
    "SLOP_HIGH",
    "SLOP_MEDIUM",
    "compare_reports",
    "corpus_report",
]

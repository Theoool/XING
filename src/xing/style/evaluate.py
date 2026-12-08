"""成稿风格评测：跟作者**自己的分布**比，不跟一个绝对阈值比。

## 为什么不用固定阈值

「Delta < 0.65 算像」这类数字来自别的语料、别的语言、别的体裁。同一个人写
深度长文和写短评，指标本来就会移动；换成中文、换成公众号，那个数字没有任何
理由继续成立。用一个外来的常数判「像不像你」，只会得到一个看起来很专业的
错误结论。

## 自包络

把作者自己的多篇正文两两算距离，得到「他自己的正常波动范围」。新稿落进去
就是正常，落到 90 分位之外才算漂移。这个判据**随作者校准**：写得稳的人包络
窄，写得散的人包络宽，两者都不该被判成异常。

## 为什么不给总分

没有校准集的「风格 82 分」是假精度，而且会诱导优化分数。这里只给分位数与
三条可执行的差异项 —— 说清楚「哪一项偏了、偏向哪里」，比给一个数字有用。
"""

from __future__ import annotations

import math
from typing import Any

from xing.style import measure

#: 落在多少分位以内算「在包络内」。90 分位是「十篇里最不一样的那一篇」，
#: 再往上就属于换了一种写法，而不是同一作者的一次波动。
IN_ENVELOPE_PERCENTILE = 0.9

#: 至少要有这么多篇才有「分布」可谈。三篇只有三个两两距离，p90 基本等于最大值 ——
#: 那时任何一篇正常的新稿都会被判成漂移。样本不够时返回 ``UNKNOWN`` 比给一个
#: 大概是错的结论好。
MIN_ENVELOPE_DOCS = 5

_ISSUE_TEXT: dict[str, str] = {
    "sentence.mean": "句子平均 {mine:.0f} 字，你自己通常是 {ref:.0f} 字。",
    "sentence.short_share": "短句占比 {mine:.0%}，你通常 {ref:.0%}。",
    "sentence.run_max": "有连续 {mine:.0f} 句长度几乎一样，你自己的文字里很少这样。",
    "paragraph.mean_chars": "段落平均 {mine:.0f} 字，你通常 {ref:.0f} 字。",
    "person.first": "第一人称占比 {mine:.0%}，你通常 {ref:.0%}。",
    "rhetoric.contrast": "「不是 A 而是 B」这类句式用得比平时多（{mine:.0%} vs {ref:.0%}）。",
    "rhetoric.question": "问句占比 {mine:.0%}，你通常 {ref:.0%}。",
    "rhetoric.absolute": "绝对化表述偏多（{mine:.0%} vs {ref:.0%}）。",
    "punct.dash": "破折号用得比平时多（每句 {mine:.2f} 个 vs {ref:.2f}）。",
    "rhythm.jump_rate": "长短句交替程度 {mine:.0%}，你通常 {ref:.0%}。",
    "lexicon.ttr": "用词重复度偏高（词种比 {mine:.2f} vs {ref:.2f}）。",
}


def envelope(fingerprints: list[dict[str, Any]]) -> dict[str, Any]:
    """作者自己的距离分布。样本不足时返回 ``{"available": False}``。"""
    usable = [f for f in fingerprints if f and not f.get("empty")]
    if len(usable) < MIN_ENVELOPE_DOCS:
        return {"available": False, "docs": len(usable)}

    distances: list[float] = []
    for i in range(len(usable)):
        for j in range(i + 1, len(usable)):
            distances.append(measure.distance(usable[i], usable[j]))
    distances.sort()

    return {
        "available": True,
        "docs": len(usable),
        "p50": round(_quantile(distances, 0.5), 4),
        "p90": round(_quantile(distances, 0.9), 4),
        "distances": distances,
    }


def evaluate(
    text: str,
    *,
    reference: dict[str, Any] | None,
    env: dict[str, Any] | None = None,
    references: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """评测一篇正文。没有参照档案时返回 ``UNKNOWN``，不编造分数。

    ``references`` 是逐篇样本指纹。给定时新稿先跟**每一篇**算距离，取中位数，
    再放进样本两两距离的分布里报分位数。为什么不能直接跟聚合指纹（中位数
    拼出来的「平均人」）比：聚合值抹掉了作者自己的波动，任何一篇真实样本
    离它都可能比样本离样本更远 —— 那会把「他本人写的」判成漂移。
    """
    samples = [item for item in (references or []) if item and not item.get("empty")]
    if (not reference or reference.get("empty")) and not samples:
        return {"verdict": "UNKNOWN", "reason": "还没有可比的风格档案", "issues": []}

    fp = measure.analyze(text)
    if fp.get("empty"):
        return {"verdict": "UNKNOWN", "reason": "正文为空", "issues": []}

    if samples:
        dist = _median([measure.distance(fp, item) for item in samples])
        if not reference or reference.get("empty"):
            reference = measure.aggregate(samples)
    else:
        dist = measure.distance(fp, reference)
    percentiles = (env or {}).get("distances") or []
    if env and env.get("available") and percentiles:
        # 中位秩：严格小于算 1，相等算 0.5。直接 ``<=`` 会在「作者所有样本
        # 距离都为 0」时把一条完全相同的正文报成 100 分位 —— 那个退化分布
        # 里没有「更远」的概念，0 就该落在中间，而不是顶上。
        below = sum(1 for d in percentiles if d < dist)
        ties = sum(1 for d in percentiles if d == dist)
        rank = (below + 0.5 * ties) / len(percentiles)
    else:
        rank = None

    issues = _issues(fp, reference or {})
    reason = None
    if rank is None:
        verdict = "UNKNOWN"
        reason = f"自包络至少需要 {MIN_ENVELOPE_DOCS} 篇样本，当前只有 {len(samples)} 篇"
    elif rank <= IN_ENVELOPE_PERCENTILE:
        verdict = "IN_ENVELOPE"
    else:
        verdict = "DRIFTED"

    return {
        "verdict": verdict,
        "reason": reason,
        "distance": dist,
        "percentile": None if rank is None else round(rank, 3),
        "envelope": {
            "p50": (env or {}).get("p50"),
            "p90": (env or {}).get("p90"),
            "docs": (env or {}).get("docs"),
        },
        "issues": issues,
    }


def _issues(fp: dict[str, Any], reference: dict[str, Any], limit: int = 3) -> list[dict[str, Any]]:
    """挑差异最大的三项，翻成人话。排的是相对差，不是绝对值 —— 句长差 5 字
    和词种比差 0.05 不是同一件事。"""
    mine = measure.vector(fp)
    ref = measure.vector(reference)
    scored: list[tuple[float, str, float, float]] = []
    for key in sorted(set(mine) & set(ref)):
        a, b = mine[key], ref[key]
        delta = abs(a - b) / (0.5 * (abs(a) + abs(b)) + 0.05)
        scored.append((delta, key, a, b))
    scored.sort(reverse=True)

    out: list[dict[str, Any]] = []
    for delta, key, a, b in scored[:limit]:
        if delta < 0.15:
            break
        template = _ISSUE_TEXT.get(key)
        if not template:
            continue
        out.append(
            {
                "type": key,
                "severity": "high" if delta >= 0.5 else "medium",
                "description": template.format(mine=a, ref=b),
            }
        )
    return out


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _quantile(ordered: list[float], q: float) -> float:
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    low = math.floor(pos)
    high = math.ceil(pos)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


__all__ = ["IN_ENVELOPE_PERCENTILE", "MIN_ENVELOPE_DOCS", "envelope", "evaluate"]

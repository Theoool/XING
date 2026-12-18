"""爆款判定：把零散互动指标折算成 0–100 的可比分数。

为什么不等同于「点赞多就是爆款」：

- 10 万赞发了两周，和 2000 赞发了两小时不是同一件事 —— 需要增速；
- 大号 10 万赞是日常，小号 2000 赞才是超常 —— 需要相对作者基线的超常系数；
- 缺指标时不能假装算过 —— 返回 UNSCORED 与置信度，而不是给 0 分或乱猜。

公式（三段各自 0–100）::

    engagement = likes + 2*comments + 3*shares + 2*saves
                 （四项全缺但给了 views 时：views * 0.02）
    reach    = 100 * log10(1 + engagement) / 6             # 100 万加权互动 = 100
    velocity = 100 * log10(1 + engagement / age_hours) / 5 # 10 万/小时 = 100
    anomaly  = 100 * ((engagement / followers) / 5)        # 互动量达粉丝 5 倍 = 100

    score = Σ(w_i * component_i) / Σ(w_i)
    w = (reach 0.45, velocity 0.35, anomaly 0.20)，只对可用分项重新归一化。

这是纯函数：不碰数据库、不调模型，可单测到 100%。
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

#: 互动加权：评论/分享的「主动投入」高于点赞，收藏代表高价值留存。
_ENGAGEMENT_WEIGHTS: dict[str, float] = {
    "likes": 1.0,
    "comments": 2.0,
    "shares": 3.0,
    "saves": 2.0,
}

#: 分项权重，仅对可用分项生效后重新归一化。
_COMPONENT_WEIGHTS: dict[str, float] = {
    "reach": 0.45,
    "velocity": 0.35,
    "anomaly": 0.20,
}

#: 没有互动四项、只给了播放量时假设的互动率。
_VIEWS_TO_ENGAGEMENT = 0.02

_REACH_CEILING_LOG = 6.0  # log10(1 + 1_000_000)
_VELOCITY_CEILING_LOG = 5.0  # log10(1 + 100_000)
_ANOMALY_CEILING_RATIO = 5.0  # engagement / followers 的满分倍数

_EMOJI_RE = re.compile("[\U0001f300-\U0001faff\u2600-\u27bf\ufe0f\u200d\u2764]")


@dataclass(frozen=True, slots=True)
class ViralityScore:
    """确定性爆款分。``score=0`` 且 ``tier=UNSCORED`` 表示没有任何可算指标。"""

    score: float
    tier: str
    confidence: str
    breakdown: dict[str, Any] = field(default_factory=dict)


def _opt_number(value: Any) -> float | None:
    """非负有限数字才算数；bool / 负数 / NaN / 字符串垃圾一律视为缺失。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _log_component(value: float, ceiling_log10: float) -> float:
    if value <= 0:
        return 0.0
    return max(0.0, min(100.0, 100.0 * math.log10(1.0 + value) / ceiling_log10))


def _tier(score: float) -> str:
    if score >= 80:
        return "S"
    if score >= 60:
        return "A"
    if score >= 40:
        return "B"
    return "C"


def score_viral(metrics: Mapping[str, Any] | None) -> ViralityScore:
    """把指标折算成爆款分。缺失项不参与加权，并显式列进 ``breakdown.missing``。"""
    metrics = dict(metrics or {})

    likes = _opt_number(metrics.get("likes"))
    comments = _opt_number(metrics.get("comments"))
    shares = _opt_number(metrics.get("shares"))
    saves = _opt_number(metrics.get("saves"))
    views = _opt_number(metrics.get("views"))
    followers = _opt_number(metrics.get("followers"))
    age_hours = _opt_number(metrics.get("age_hours"))

    interaction_values = {
        "likes": likes,
        "comments": comments,
        "shares": shares,
        "saves": saves,
    }
    present = {key: value for key, value in interaction_values.items() if value is not None}

    engagement: float | None = None
    engagement_source: str | None = None
    if present:
        engagement = sum(value * _ENGAGEMENT_WEIGHTS[key] for key, value in present.items())
        engagement_source = "weighted_interactions"
    elif views is not None:
        engagement = views * _VIEWS_TO_ENGAGEMENT
        engagement_source = "views_x_0.02"

    if engagement is None:
        return ViralityScore(
            score=0.0,
            tier="UNSCORED",
            confidence="NONE",
            breakdown={
                "engagement": None,
                "engagement_source": None,
                "reach_score": None,
                "velocity_score": None,
                "anomaly_score": None,
                "velocity_per_hour": None,
                "anomaly_ratio": None,
                "components_used": [],
                "missing": ["engagement"],
                "weights": dict(_COMPONENT_WEIGHTS),
                "tier": "UNSCORED",
                "confidence": "NONE",
            },
        )

    components: dict[str, float] = {"reach": _log_component(engagement, _REACH_CEILING_LOG)}
    velocity_per_hour: float | None = None
    anomaly_ratio: float | None = None

    if age_hours is not None and age_hours > 0:
        velocity_per_hour = engagement / age_hours
        components["velocity"] = _log_component(velocity_per_hour, _VELOCITY_CEILING_LOG)
    if followers is not None and followers > 0:
        anomaly_ratio = engagement / followers
        components["anomaly"] = max(0.0, min(100.0, 100.0 * anomaly_ratio / _ANOMALY_CEILING_RATIO))

    total_weight = sum(_COMPONENT_WEIGHTS[name] for name in components)
    score = round(
        sum(_COMPONENT_WEIGHTS[name] * value for name, value in components.items()) / total_weight,
        2,
    )
    score = max(0.0, min(100.0, score))

    missing = [name for name in ("reach", "velocity", "anomaly") if name not in components]
    used = [name for name in ("reach", "velocity", "anomaly") if name in components]
    confidence = {3: "HIGH", 2: "MEDIUM"}.get(len(used), "LOW")
    tier = _tier(score)

    return ViralityScore(
        score=score,
        tier=tier,
        confidence=confidence,
        breakdown={
            "engagement": round(engagement, 2),
            "engagement_source": engagement_source,
            "reach_score": round(components["reach"], 2),
            "velocity_score": round(components["velocity"], 2)
            if "velocity" in components
            else None,
            "anomaly_score": round(components["anomaly"], 2) if "anomaly" in components else None,
            "velocity_per_hour": round(velocity_per_hour, 2)
            if velocity_per_hour is not None
            else None,
            "anomaly_ratio": round(anomaly_ratio, 3) if anomaly_ratio is not None else None,
            "components_used": used,
            "missing": missing,
            "weights": dict(_COMPONENT_WEIGHTS),
            "tier": tier,
            "confidence": confidence,
        },
    )


def content_signals(title: str, body: str) -> dict[str, Any]:
    """标题/正文的确定性启发式信号（只做展示与评测特征，不参与打分）。"""
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n|\n", body or "") if part.strip()]
    body_chars = len(body or "")
    return {
        "title_chars": len(title or ""),
        "title_has_number": bool(re.search(r"\d", title or "")),
        "title_has_question": ("?" in (title or "")) or ("？" in (title or "")),
        "body_chars": body_chars,
        "paragraph_count": len(paragraphs),
        "avg_paragraph_chars": round(body_chars / len(paragraphs), 1) if paragraphs else 0.0,
        "question_count": (body or "").count("?") + (body or "").count("？"),
        "has_emoji": bool(_EMOJI_RE.search(body or "") or _EMOJI_RE.search(title or "")),
    }


__all__ = ["ViralityScore", "content_signals", "score_viral"]

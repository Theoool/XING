"""标题风格指纹：与正文分开学。

标题不是「短正文」。正文学句长与段落节奏，标题学的是**注意力的取舍**：
多长、是否提问、是否用数字、标点怎么用、有没有极限词。把正文指纹套到
标题上，会得到一组没有解释力的数字；所以这里单独一套 ``title.v1``。
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

SCHEMA = "title.v1"

#: 标题长度分档。与公众号常见阅读习惯对齐：太短没信息，太长在信息流里被截断。
SHORT = 12
LONG = 28

_EXTREME = (
    "震惊",
    "必看",
    "史上最",
    "第一",
    "唯一",
    "顶级",
    "惊艳",
    "炸裂",
    "刷屏",
    "爆款",
    "无敌",
    "绝对",
    "全网",
)
_DIGIT = re.compile(r"\d")
_SPACE = re.compile(r"\s")


def analyze_title(title: str) -> dict[str, Any]:
    text = (title or "").strip()
    chars = len(_SPACE.sub("", text))
    if not chars:
        return {"schema": SCHEMA, "empty": True}
    return {
        "schema": SCHEMA,
        "chars": chars,
        "question": text.rstrip().endswith(("？", "?")),
        "digit": bool(_DIGIT.search(text)),
        "starts_number": bool(text[:1] and _DIGIT.match(text[:1])),
        "colon": "：" in text or ":" in text,
        "dash": "—" in text or "-" in text,
        "quote": any(q in text for q in ("“", "”", "「", "」", "『", "』")),
        "extreme": any(word in text for word in _EXTREME),
    }


def aggregate(titles: list[dict[str, Any]]) -> dict[str, Any]:
    usable = [item for item in titles if item and not item.get("empty")]
    if not usable:
        return {"schema": SCHEMA, "empty": True}

    lengths = [int(item["chars"]) for item in usable]
    count = len(usable)
    return {
        "schema": SCHEMA,
        "count": count,
        "length": {
            "mean": _round(_mean(lengths)),
            "median": _round(_median(lengths)),
            "sd": _round(_sd(lengths)),
            "short_share": _round(sum(1 for n in lengths if n <= SHORT) / count),
            "long_share": _round(sum(1 for n in lengths if n >= LONG) / count),
        },
        "rates": {
            key: _round(sum(1 for item in usable if item.get(key)) / count)
            for key in (
                "question",
                "digit",
                "starts_number",
                "colon",
                "dash",
                "quote",
                "extreme",
            )
        },
    }


def render(
    fingerprint: dict[str, Any] | None,
    rules: dict[str, Any] | None = None,
    *,
    max_lines: int = 7,
) -> str | None:
    """把标题指纹翻成标题编辑能执行的偏好。"""
    if not fingerprint or fingerprint.get("empty"):
        return None
    length = fingerprint.get("length") or {}
    rates = fingerprint.get("rates") or {}
    lines: list[str] = [
        f"【标题偏好】（来自 {int(fingerprint.get('count') or 0)} 个历史标题）"
    ]

    mean = float(length.get("mean") or 0)
    median = float(length.get("median") or 0)
    if mean:
        tail = ""
        if float(length.get("short_share") or 0) >= 0.4:
            tail = "，偏短"
        elif float(length.get("long_share") or 0) >= 0.4:
            tail = "，偏长"
        lines.append(f"长度平均 {mean:.0f} 字、中位 {median:.0f} 字{tail}。")

    if float(rates.get("question") or 0) >= 0.25:
        lines.append("常用问句标题，把读者的问题直接放进标题。")
    elif float(rates.get("question") or 0) <= 0.05:
        lines.append("很少用问句标题，多用判断或陈述。")

    if float(rates.get("digit") or 0) >= 0.4:
        lines.append("常用数字，标题里给出可数的信息。")
    elif float(rates.get("digit") or 0) <= 0.1:
        lines.append("很少用数字开头或数字清单。")

    marks: list[str] = []
    if float(rates.get("colon") or 0) >= 0.3:
        marks.append("冒号")
    if float(rates.get("dash") or 0) >= 0.2:
        marks.append("破折号")
    if float(rates.get("quote") or 0) >= 0.2:
        marks.append("引号")
    if marks:
        lines.append("常用标点：" + "、".join(marks) + "。")

    if float(rates.get("extreme") or 0) <= 0.05:
        lines.append("少用极限词（震惊、必看、史上最、第一、唯一）。")

    banned = [str(word).strip() for word in (rules or {}).get("banned") or [] if str(word).strip()]
    if banned:
        lines.append("标题禁用词：" + "、".join(banned[:20]) + "。")

    return "\n".join(lines[:max_lines])


def _mean(nums: Sequence[float]) -> float:
    return sum(nums) / len(nums) if nums else 0.0


def _median(nums: Sequence[float]) -> float:
    ordered = sorted(nums)
    if not ordered:
        return 0.0
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _sd(nums: Sequence[float]) -> float:
    if len(nums) < 2:
        return 0.0
    mean = _mean(nums)
    return math.sqrt(sum((n - mean) ** 2 for n in nums) / (len(nums) - 1))


def _round(value: float) -> float:
    return round(float(value), 3)


__all__ = ["LONG", "SCHEMA", "SHORT", "aggregate", "analyze_title", "render"]

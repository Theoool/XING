"""Deterministic Chinese AI-style scanner.

This is an editorial hint, not an authorship detector. It looks for a small,
explainable set of template phrases, inflated vocabulary and mechanical
sentence structures so the humanizer Skill can show what it changed. The
result is a pure function of the input text and this module's rule version.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

SCHEMA = "slop.v1"

_SENTENCE = re.compile(r"[^。！？!?…\n]*[。！？!?…]+[」』”’）)]*|[^。！？!?…\n]+")
_PARAGRAPH = re.compile(r"\n+")
_BULLET = re.compile(r"^\s*(?:[-*+]\s+|\d+[.、．)]\s+)", re.MULTILINE)
_BOLD = re.compile(r"\*\*[^*\n]{1,80}\*\*")
_DASH = re.compile(r"——|--+")

# (category, human-readable pattern name, weight, compiled matcher)
_RULES: tuple[tuple[str, str, int, re.Pattern[str]], ...] = (
    (
        "filler",
        "空泛铺垫与权威腔",
        4,
        re.compile(
            r"值得注意的是|需要指出的是|不可忽视的是|不可否认的是|需要明确的是|"
            r"不难发现|显而易见|众所周知|毋庸置疑"
        ),
    ),
    (
        "filler",
        "模板化总结连接语",
        4,
        re.compile(r"综上所述|总而言之|总的来说|由此可见"),
    ),
    (
        "filler",
        "大背景式开场",
        3,
        re.compile(r"在当今[^，。！？\n]{0,16}(?:时代|社会|世界)|随着[^，。！？\n]{0,28}的发展"),
    ),
    (
        "buzzword",
        "抽象高频大词",
        3,
        re.compile(
            r"赋能|抓手|闭环|生态|维度|重塑|助力|深远影响|重要意义|底层逻辑|"
            r"核心密码|核心要义|深刻变革|全面提升|持续深化|价值最大化|全方位|"
            r"多维度|系统性"
        ),
    ),
    (
        "formula",
        "机械对比或递进句式",
        5,
        re.compile(
            r"不是[^，。！？；\n]{1,24}[，]?而是|"
            r"并非[^，。！？；\n]{1,24}[，]?而是|"
            r"不只是[^，。！？；\n]{1,24}[，]?更是|"
            r"不仅[^，。！？；\n]{1,24}[，]?(?:而且|更是|还)|"
            r"与其说[^，。！？；\n]{1,24}[，]?不如说"
        ),
    ),
    (
        "slogan",
        "口号式或升华式收束",
        4,
        re.compile(
            r"未来可期|任重道远|行稳致远|共同迎接|携手(?:并进|共创|同行)|新的篇章|"
            r"新征程|值得每一个人|让我们(?:一起|共同)|"
            r"真正的[^，。！？\n]{0,12}才(?:刚刚|刚刚才)?开始"
        ),
    ),
    (
        "sequence",
        "首先/其次/最后机械分段",
        1,
        re.compile(r"首先|其次|再次|最后"),
    ),
)


def scan(text: str) -> dict[str, Any]:
    """Return deterministic, explainable style signals for Chinese text."""
    body = (text or "").strip()
    if not body:
        return {
            "schema": SCHEMA,
            "score": 0,
            "risk": "LOW",
            "char_count": 0,
            "metrics": _metrics("", [], []),
            "hits": [],
            "suggestions": ["正文为空，跳过风格扫描。"],
        }

    sentences = _sentences(body)
    paragraphs = [part.strip() for part in _PARAGRAPH.split(body) if part.strip()]
    metrics = _metrics(body, sentences, paragraphs)

    hits: list[dict[str, Any]] = []
    for category, label, weight, matcher in _RULES:
        count = len(matcher.findall(body))
        if not count:
            continue
        examples: list[str] = []
        for sentence in sentences:
            if matcher.search(sentence) and sentence not in examples:
                examples.append(sentence[:120])
            if len(examples) == 3:
                break
        hits.append(
            {
                "category": category,
                "pattern": label,
                "count": count,
                "weight": weight,
                "examples": examples,
            }
        )

    raw_score = sum(int(hit["count"]) * int(hit["weight"]) for hit in hits)
    if metrics["sequence_count"] >= 3:
        raw_score += 6
    if metrics["bold_count"] >= 6:
        raw_score += 4
    if metrics["bullet_count"] >= 8:
        raw_score += 4
    raw_score += _uniform_paragraph_penalty(paragraphs)

    score = min(100, int(raw_score))
    if score >= 30:
        risk = "HIGH"
    elif score >= 12:
        risk = "MEDIUM"
    else:
        risk = "LOW"

    hits.sort(key=lambda item: (-int(item["weight"]), -int(item["count"]), str(item["pattern"])))
    return {
        "schema": SCHEMA,
        "score": score,
        "risk": risk,
        "char_count": _chars(body),
        "metrics": metrics,
        "hits": hits,
        "suggestions": _suggestions(hits, metrics, risk),
    }


def _metrics(
    body: str, sentences: Sequence[str], paragraphs: Sequence[str]
) -> dict[str, Any]:
    lengths = [_chars(sentence) for sentence in sentences]
    para_lengths = [_chars(paragraph) for paragraph in paragraphs]
    flags = [line for line in body.splitlines() if _BULLET.match(line)]
    return {
        "paragraph_count": len(paragraphs),
        "sentence_count": len(sentences),
        "avg_sentence_chars": _round(_mean(lengths)),
        "sentence_length_std": _round(_sd(lengths)),
        "short_sentence_ratio": _round(_share(lengths, lambda n: n <= 12)),
        "bullet_count": len(flags),
        "bold_count": len(_BOLD.findall(body)),
        "dash_count": len(_DASH.findall(body)),
        "sequence_count": len(re.findall(r"首先|其次|再次|最后", body)),
        "paragraph_length_cv": _round(_cv(para_lengths)),
    }


def _suggestions(
    hits: Sequence[dict[str, Any]], metrics: dict[str, Any], risk: str
) -> list[str]:
    categories = {str(hit["category"]) for hit in hits}
    suggestions: list[str] = []
    if "filler" in categories:
        suggestions.append("删除不增加信息的铺垫、总结语和解释性连接语。")
    if "buzzword" in categories:
        suggestions.append("把抽象大词换回具体动作、对象、数字或结果。")
    if "formula" in categories:
        suggestions.append("检查机械对比和递进句式；只有确实在纠偏或强调时才保留。")
    if "slogan" in categories:
        suggestions.append("结尾不要强行升华，回到具体事实、判断或行动。")
    if metrics["sequence_count"] >= 3:
        suggestions.append("检查“首先、其次、最后”是否必要；不是操作步骤时改成真实逻辑关系。")
    if metrics["bold_count"] >= 6:
        suggestions.append("减少满屏加粗，让段落本身承担重点。")
    if metrics["bullet_count"] >= 8:
        suggestions.append("连续列表过多时，考虑把相关信息合并成自然段。")
    if not suggestions and risk == "LOW":
        suggestions.append("未命中固定模式；仍需结合事实、语气和作者样本人工审阅。")
    return suggestions


def _uniform_paragraph_penalty(paragraphs: Sequence[str]) -> int:
    lengths = [_chars(part) for part in paragraphs]
    if len(lengths) >= 5 and _cv(lengths) < 0.18:
        return 4
    return 0


def _sentences(text: str) -> list[str]:
    found = [match.group(0).strip() for match in _SENTENCE.finditer(text)]
    return [sentence for sentence in found if _chars(sentence) > 0]


def _chars(text: str) -> int:
    return len(re.sub(r"\s", "", text))


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _sd(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = _mean(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))


def _share(values: Sequence[float], predicate: Any) -> float:
    return sum(1 for value in values if predicate(value)) / len(values) if values else 0.0


def _cv(values: Sequence[float]) -> float:
    mean = _mean(values)
    return _sd(values) / mean if mean else 0.0


def _round(value: float) -> float:
    return round(float(value), 3)


__all__ = ["SCHEMA", "scan"]
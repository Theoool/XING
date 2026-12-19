"""写作多样性：负样例 + 生成后相似度检查。

这里刻意**不做结构库**。文章结构由模型在 IP 上下文里自己判断；系统只负责
两件事：

1. 把最近几篇文章的进入方式和收尾作为**负样例**放进 prompt，明确告诉模型
   不要复用；
2. 生成后检查开头/结尾与最近文章的字面相似度，太像就只重写那一小段。

约束放在“不要写成什么样”，而不是“必须按第 3 号结构写”。这样不同 IP 可以
用完全不同的结构，平台不需要枚举。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

#: 相似度阈值：8 字窗口的字符包含率。精确重复为 1.0。
SIMILARITY_THRESHOLD = 0.4
#: 与最近文章的结构签名相似度达到此值时，整篇重排一次（只改结构，不改事实）。
STRUCTURE_REWRITE_THRESHOLD = 0.78
_NGRAM = 8


@dataclass(frozen=True, slots=True)
class RecentWork:
    """最近一篇文章的负样例。``shape`` 是 ``xing.style.shape.signature`` 的结果。"""

    title: str
    opening: str
    middle: str
    closing: str
    shape: dict[str, Any] | None = None


def _paragraphs(body: str) -> list[str]:
    return [part.strip() for part in re.split(r"\n\s*\n", body.strip()) if part.strip()]


def first_paragraph(body: str) -> str:
    parts = _paragraphs(body)
    return parts[0] if parts else ""


def last_paragraph(body: str) -> str:
    parts = _paragraphs(body)
    return parts[-1] if parts else ""


def replace_first_paragraph(body: str, text: str) -> str:
    parts = re.split(r"\n\s*\n", body.strip(), maxsplit=1)
    if len(parts) == 1:
        return text.strip()
    return text.strip() + "\n\n" + parts[1]


def replace_last_paragraph(body: str, text: str) -> str:
    parts = re.split(r"\n\s*\n", body.strip())
    if len(parts) == 1:
        return text.strip()
    return "\n\n".join([*parts[:-1], text.strip()])


def _ngrams(text: str) -> set[str]:
    clean = "".join(str(text or "").split())
    if not clean:
        return set()
    size = min(_NGRAM, len(clean))
    return {clean[index : index + size] for index in range(len(clean) - size + 1)}


def similarity(left: str, right: str) -> float:
    """字符 n-gram 包含率。看“短的那段有多少被另一段覆盖”。"""

    a = _ngrams(left)
    b = _ngrams(right)
    if not a or not b:
        return 0.0
    return round(len(a & b) / min(len(a), len(b)), 4)


def most_similar(
    text: str, candidates: Sequence[tuple[str, str]]
) -> tuple[float, str]:
    """返回 (最高相似度, 对应标题)。空候选返回 (0, "")。"""

    best_score = 0.0
    best_label = ""
    for label, candidate in candidates:
        score = similarity(text, candidate)
        if score > best_score:
            best_score = score
            best_label = str(label or "")
    return best_score, best_label


def render_recent_works_block(works: Sequence[RecentWork]) -> str:
    """最近文章的负样例块。没有最近文章时返回空串。"""

    if not works:
        return ""
    lines = ["【最近写过的文章：本篇不要复用这些进入方式、结构和收尾】"]
    for index, work in enumerate(works[:3], 1):
        lines.append(f"{index}.《{work.title}》")
        if work.opening:
            lines.append(f"   开头：{work.opening[:100]}")
        if work.closing:
            lines.append(f"   结尾：{work.closing[:100]}")
        if work.shape:
            heads = [str(item) for item in work.shape.get("headings") or []][:5]
            kinds = "".join(str(item) for item in work.shape.get("paragraph_kinds") or [])
            if heads:
                lines.append("   小标题：" + " / ".join(heads))
            if kinds:
                lines.append("   段落节律：" + kinds[:24])
    lines.append(
        "要求：不要复用其中的具体场景、物件、人物、动作、句式或连续 8 个字以上的表达；"
        "不要沿用同样的小标题和段落节律（开头-展开-收尾的节奏要换）；"
        "如果选题必须使用相似素材，换一个进入角度。"
    )
    return "\n".join(lines)


def shape_similarity(text: str, works: Sequence[RecentWork]) -> tuple[float, str]:
    """正文与最近文章的**结构**相似度（小标题 / 段落节律 / 首尾功能）。

    与 ``most_similar`` 的字符相似度互补：句子全换了但结构是同一个模子时，
    只有这里能看出来。返回 (最高分, 最像的标题)。
    """
    from xing.style import shape as shape_tools

    current = shape_tools.signature(text)
    best_score = 0.0
    best_label = ""
    for work in works:
        if not work.shape:
            continue
        score = shape_tools.similarity(current, work.shape)
        if score > best_score:
            best_score = score
            best_label = str(work.title or "")
    return round(best_score, 4), best_label


def normalize_voice_rules(voice: dict[str, Any]) -> tuple[list[str], str]:
    """把旧战略里几个“每篇必须”的写法软化成可轮换的约束。

    只替换已知会导致同质化的固定句，不改用户写下的其他偏好。
    """

    raw_do = voice.get("do")
    do = (
        [str(item).strip() for item in raw_do or [] if str(item).strip()]
        if isinstance(raw_do, list)
        else []
    )
    normalized: list[str] = []
    for item in do:
        if "具体的小事开头" in item or "用小事开头" in item:
            normalized.append(
                "开头必须具体，但形式要轮换：场景、物件、对话、数据、反例、动作、记忆、问题；"
                "不要每篇都用同一种"
            )
        elif "第一人称" in item and ("失败" in item or "幼稚" in item):
            normalized.append(
                "第一人称或近距离观察；可以写自己的失败，也可以写他人的处境；不要每篇都自我审判"
            )
        else:
            normalized.append(item)

    ending = str(voice.get("ending") or "").strip()
    if ending and ("落回一个动作" in ending or "落回一个画面" in ending):
        ending = (
            "结尾自然收束；动作、画面、大白话、问题、反例、未解决的边都可以；"
            "不要每篇都用同一种"
        )
    return normalized, ending


def normalize_guard(text: str) -> str:
    """把 workspace brief 里过窄的 guard 改成可轮换的表达。"""

    value = str(text or "").strip()
    if "具体小事开头" in value or "具体的小事开头" in value:
        return "开头必须具体，但形式可轮换（场景、物件、对话、数据、反例、动作、记忆、问题）"
    if value.startswith("全文使用第一人称"):
        return "以第一人称或近距离观察为主，允许写他人的处境"
    return value


__all__ = [
    "RecentWork",
    "SIMILARITY_THRESHOLD",
    "STRUCTURE_REWRITE_THRESHOLD",
    "first_paragraph",
    "last_paragraph",
    "most_similar",
    "normalize_guard",
    "normalize_voice_rules",
    "render_recent_works_block",
    "replace_first_paragraph",
    "replace_last_paragraph",
    "shape_similarity",
    "similarity",
]

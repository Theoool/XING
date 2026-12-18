"""文章结构签名：小标题、段落节律、首尾功能。

字面相似度（``creative.diversity.similarity``）只能抓「同一句话」。AI 稿真正
的同质化更多是结构级的：每篇都是「设问开头 → 三个并列小标题 → 升华结尾」，
句子全换了，读起来还是一个模子。

这里给出一份确定的、可复现的结构签名：

    headings           小标题序列（去空白）
    paragraph_kinds    段落长度节律（S < 40 字 / M < 120 字 / L ≥ 120 字）
    opening / closing  首段 / 末段的功能类型

纯函数，不调模型、不读配置；同输入同输出。
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

#: 段落长度分档（字）。
SHORT_PARA = 40
MEDIUM_PARA = 120

#: 伪段落的目标长度（整块文本没有换行时，与 measure 同口径）。
_PSEUDO_PARA_CHARS = 110

_WS = re.compile(r"\s+")
_PARAGRAPH = re.compile(r"\n+")
_HEADING_LINE = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
_SENTENCE = re.compile(r"[^。！？!?…\n]*[。！？!?…]+[」』”’）)]*|[^。！？!?…\n]+")
_DIGIT = re.compile(r"\d")
_SCENE = re.compile(r"我|我们|那天|上周|去年|昨天|今天|记得|朋友|母亲|父亲|老板|同事|孩子")
_JUDGMENT = re.compile(r"不是|并非|其实|真正|问题在于|本质上|与其")
_CALL = re.compile(r"你|大家|不妨|试试|下次|评论区|欢迎|留言")
_CLOSURE = re.compile(r"所以|因此|最终|说到底|归根结底|总之|由此可见")


def _chars(text: str) -> int:
    return len(_WS.sub("", text or ""))


def headings(body: str) -> list[str]:
    """Markdown 小标题序列（去空白）。"""
    found: list[str] = []
    for match in _HEADING_LINE.finditer(body or ""):
        text = _WS.sub("", match.group(1))
        if text:
            found.append(text)
    return found


def prose_paragraphs(body: str) -> list[str]:
    """正文段落（跳过小标题）。整块无换行的稿子按句子聚成伪段落。"""
    parts = [part.strip() for part in _PARAGRAPH.split(body or "") if part.strip()]
    kept: list[str] = []
    for part in parts:
        lines = [
            line for line in part.splitlines() if line.strip() and not _HEADING_LINE.match(line)
        ]
        if lines:
            kept.append("\n".join(lines))
    if len(kept) <= 1 and _chars(body) > 4 * SHORT_PARA:
        sentences = [
            match.group(0).strip()
            for match in _SENTENCE.finditer(body or "")
            if _chars(match.group(0)) > 0
        ]
        if len(sentences) >= 4:
            kept, buf, used = [], [], 0
            for sentence in sentences:
                buf.append(sentence)
                used += _chars(sentence)
                if used >= _PSEUDO_PARA_CHARS:
                    kept.append("".join(buf))
                    buf, used = [], 0
            if buf:
                kept.append("".join(buf))
    return kept


def paragraph_kinds(body: str) -> list[str]:
    """段落长度节律：S / M / L 的序列。"""
    kinds: list[str] = []
    for paragraph in prose_paragraphs(body):
        size = _chars(paragraph)
        if size < SHORT_PARA:
            kinds.append("S")
        elif size < MEDIUM_PARA:
            kinds.append("M")
        else:
            kinds.append("L")
    return kinds


def opening_kind(body: str) -> str:
    """首段功能：QUESTION / DATA / SCENE / JUDGMENT / OTHER。"""
    paragraphs = prose_paragraphs(body)
    first = paragraphs[0] if paragraphs else (body or "")
    head = _WS.sub("", first)[:40]
    if not head:
        return "OTHER"
    if "？" in head or "?" in head:
        return "QUESTION"
    if _DIGIT.search(head):
        return "DATA"
    if _JUDGMENT.search(head):
        return "JUDGMENT"
    if _SCENE.search(head):
        return "SCENE"
    return "OTHER"


def closing_kind(body: str) -> str:
    """末段功能：QUESTION / CALL / CLOSURE / OTHER。"""
    paragraphs = prose_paragraphs(body)
    last = paragraphs[-1] if paragraphs else (body or "")
    sentences = [
        match.group(0).strip()
        for match in _SENTENCE.finditer(last)
        if _chars(match.group(0)) > 0
    ]
    tail = _WS.sub("", sentences[-1] if sentences else last)
    if not tail:
        return "OTHER"
    if tail.endswith(("？", "?")):
        return "QUESTION"
    if _CLOSURE.search(tail):
        return "CLOSURE"
    if _CALL.search(tail):
        return "CALL"
    return "OTHER"


def signature(body: str) -> dict[str, Any]:
    """一份完整的结构签名。"""
    return {
        "headings": headings(body),
        "paragraph_kinds": paragraph_kinds(body),
        "opening": opening_kind(body),
        "closing": closing_kind(body),
    }


def similarity(left: dict[str, Any], right: dict[str, Any]) -> float:
    """两份结构签名有多像同一个模子（0~1）。

    四个维度：小标题 Jaccard、段落节律序列相似度、开头功能、结尾功能。
    缺失的维度不参与加权（按剩余权重归一）—— 没写小标题不是「不像」。
    """
    parts: list[tuple[float, float]] = []

    left_heads = {str(item) for item in left.get("headings") or []}
    right_heads = {str(item) for item in right.get("headings") or []}
    if left_heads or right_heads:
        parts.append((0.35, len(left_heads & right_heads) / len(left_heads | right_heads)))

    left_kinds = "".join(str(item) for item in left.get("paragraph_kinds") or [])
    right_kinds = "".join(str(item) for item in right.get("paragraph_kinds") or [])
    if left_kinds and right_kinds:
        parts.append((0.35, SequenceMatcher(None, left_kinds, right_kinds).ratio()))

    for key in ("opening", "closing"):
        value_left = str(left.get(key) or "")
        value_right = str(right.get(key) or "")
        if not value_left or not value_right or value_left == value_right == "OTHER":
            continue
        parts.append((0.15, 1.0 if value_left == value_right else 0.0))

    if not parts:
        return 0.0
    total = sum(weight for weight, _ in parts)
    return round(sum(weight * value for weight, value in parts) / total, 4)


def shared_headings(left: dict[str, Any], right: dict[str, Any]) -> list[str]:
    """两份签名里重复的小标题。"""
    right_heads = {str(item) for item in right.get("headings") or []}
    return [str(item) for item in (left.get("headings") or []) if str(item) in right_heads]


__all__ = [
    "MEDIUM_PARA",
    "SHORT_PARA",
    "closing_kind",
    "headings",
    "opening_kind",
    "paragraph_kinds",
    "prose_paragraphs",
    "shared_headings",
    "signature",
    "similarity",
]

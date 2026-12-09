"""引用定位：把一句话钉回原文的一个区间。

两件事必须一起成立才有意义：

1. **能定位**：quote 真的出现在原文（全文优先，摘要次之）；
2. **能分类**：定位在摘要里的引用只能是 PARTIAL —— 摘要不是原文，
   它本身可能是模型或编辑的改写。

不定位到就不建 span。宁可少一条，不可把「找不到」当成「已验证」。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

#: 进 prompt 的窗口大小（quote 前后各 300 字）。
WINDOW_CHARS = 300


@dataclass(frozen=True, slots=True)
class SpanDraft:
    start: int
    end: int
    quote: str
    window: str
    origin: str  # FULLTEXT | SNIPPET


def normalize(text: str) -> str:
    return "".join(text.split()).lower()


def quote_hash(quote: str) -> str:
    return hashlib.sha1(normalize(quote).encode("utf-8")).hexdigest()


def locate(text: str | None, quote: str) -> tuple[int, int] | None:
    """在原文里定位 quote。

    先精确匹配；失败时用「允许任意空白」的正则再试一次 —— 模型抄写时经常
    在标点后多一个空格，或者把全角空格换成半角。两次都失败就返回 None，
    由调用方决定降级，而不是模糊匹配到别处。
    """
    if not text or not quote:
        return None
    start = text.find(quote)
    if start >= 0:
        return start, start + len(quote)

    chars = [char for char in quote if not char.isspace()]
    if not chars:
        return None
    pattern = r"\s*".join(re.escape(char) for char in chars)
    match = re.search(pattern, text)
    if match is None:
        return None
    return match.start(), match.end()


def build_span(
    *, full_text: str | None, summary: str | None, quote: str
) -> SpanDraft | None:
    """优先全文，其次摘要。返回 None 表示两处都定位不到。"""
    located = locate(full_text, quote)
    if located is not None and full_text is not None:
        start, end = located
        return SpanDraft(
            start=start,
            end=end,
            quote=full_text[start:end],
            window=full_text[max(0, start - WINDOW_CHARS) : end + WINDOW_CHARS],
            origin="FULLTEXT",
        )
    located = locate(summary, quote)
    if located is not None and summary is not None:
        start, end = located
        return SpanDraft(
            start=start,
            end=end,
            quote=summary[start:end],
            window=summary[max(0, start - WINDOW_CHARS) : end + WINDOW_CHARS],
            origin="SNIPPET",
        )
    return None


_FACT_HINT = re.compile(r"\d|[一二三四五六七八九十]年|%|％|亿元|万元")


def claim_kind(text: str) -> str:
    """带数字/金额/比例的断言按 FACT 处理，其余按 INFERENCE。

    这是保守方向：把推断标成事实的代价，远大于把事实标成推断。
    """
    return "FACT" if _FACT_HINT.search(text) else "INFERENCE"


def claim_hash(text: str) -> str:
    return hashlib.sha1(normalize(text).encode("utf-8")).hexdigest()


__all__ = [
    "WINDOW_CHARS",
    "SpanDraft",
    "build_span",
    "claim_hash",
    "claim_kind",
    "locate",
    "normalize",
    "quote_hash",
]

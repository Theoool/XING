"""母文复用检测：变体不能只是母文的缩写。

``variant.*`` 以前只查「引文能不能回指母文」。结果模型把母文的句子、开头、
小标题原样搬进短帖，只是删了几段 —— 读起来就是「AI 在缩写」，不是「换一个
平台重新讲一遍」。这里量四件事，全部是确定的字符级指标，不调模型：

- 最长公共片段（先去掉空白与直接引语 —— 引文本来就该与母文一致）；
- 开头第一句是否原样出现在母文里；
- 小标题是否照搬（``## 小标题``）；
- 12 字滑窗命中率：复用「面积」。

阈值只决定 ``level``，拦不拦由调用方（``variant_handler``）决定。
"""

from __future__ import annotations

import re
from typing import Any

SCHEMA = "reuse.v1"

#: 连续同文达到这个长度算「照抄」，调用方应拒绝落库。
REUSE_HARD_LIMIT = 24
#: 提示阈值：写进报告，不单独拦截。
REUSE_WARN_LIMIT = 12
#: 滑窗大小（字）。
NGRAM = 12
#: 复用面积占比达到这个值也记 WARN。
AREA_WARN_RATIO = 0.25

_WS = re.compile(r"\s+")
_QUOTED = re.compile(r"“[^”]{1,200}”|「[^」]{1,200}」|『[^』]{1,200}』|\"[^\"]{1,200}\"")
_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
_SENTENCE_END = re.compile(r"[。！？!?…\n]")


def normalize(text: str) -> str:
    """去掉所有空白：换行、缩进不该影响「是不是同一句话」的判断。"""
    return _WS.sub("", text or "")


def strip_quoted(text: str) -> str:
    """去掉直接引语：引文与母文一致是应该的，不算复用。"""
    return _QUOTED.sub("", text or "")


def longest_common_run(left: str, right: str) -> tuple[int, str]:
    """最长公共子串（滚动 DP，O(len(left) * len(right))）。"""
    if not left or not right:
        return 0, ""
    if len(left) > len(right):
        left, right = right, left
    prev = [0] * (len(left) + 1)
    best = 0
    end = 0
    for j, ch in enumerate(right, start=1):
        cur = [0] * (len(left) + 1)
        for i, other in enumerate(left, start=1):
            if other == ch:
                value = prev[i - 1] + 1
                cur[i] = value
                if value > best:
                    best = value
                    end = j
        prev = cur
    return best, right[end - best : end]


def ngram_overlap_ratio(variant: str, source: str, n: int = NGRAM) -> float:
    """12 字滑窗命中率：变体有多大面积是从母文原样搬来的。"""
    if len(variant) < n or not source:
        return 0.0
    windows = {variant[i : i + n] for i in range(len(variant) - n + 1)}
    if not windows:
        return 0.0
    hits = sum(1 for window in windows if window in source)
    return round(hits / len(windows), 3)


def opening_reused(source: str, variant: str, *, min_chars: int = 10) -> bool:
    """变体的第一句是否原样出现在母文里（首屏照搬）。"""
    first = _SENTENCE_END.split((variant or "").strip(), 1)[0]
    first = normalize(first)
    if len(first) < min_chars:
        return False
    return first in source


def headings_shared(source: str, variant: str) -> list[str]:
    """变体里照搬自母文的小标题。"""
    found = [normalize(match.group(1)) for match in _HEADING.finditer(variant or "")]
    return [heading for heading in found if heading and heading in source]


def reuse_report(*, source: str, variant: str) -> dict[str, Any]:
    """一份可落库的复用报告。``level``：OK / WARN / COPY。"""
    src = normalize(source)
    body = normalize(strip_quoted(variant))
    longest, snippet = longest_common_run(body, src)
    ratio = ngram_overlap_ratio(body, src)
    opening = opening_reused(src, body)
    headings = headings_shared(src, variant or "")
    if longest >= REUSE_HARD_LIMIT:
        level = "COPY"
    elif longest >= REUSE_WARN_LIMIT or opening or headings or ratio >= AREA_WARN_RATIO:
        level = "WARN"
    else:
        level = "OK"
    return {
        "schema": SCHEMA,
        "level": level,
        "longest_common_run": longest,
        "longest_common_text": snippet,
        "ngram_12_ratio": ratio,
        "opening_reused": opening,
        "headings_reused": headings,
    }


__all__ = [
    "REUSE_HARD_LIMIT",
    "REUSE_WARN_LIMIT",
    "SCHEMA",
    "headings_shared",
    "longest_common_run",
    "ngram_overlap_ratio",
    "normalize",
    "opening_reused",
    "reuse_report",
    "strip_quoted",
]

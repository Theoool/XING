"""token 估算的唯一实现。

以前有两份：``knowledge/chunker`` 一份（空白不计、0 表示空串），
``services/context_service`` 一份（空串也返回 1）。两份估算在「同一条证据
在写作链和对话链各算多少」上给出不同答案，成本报表因此不可比。
这里保留 chunker 的语义（空串 = 0），另一份改成本模块的再导出。
"""

from __future__ import annotations

import re

_CJK = re.compile(r"[\u4e00-\u9fff]")


def estimate_tokens(text: str) -> int:
    """混合语言估算：中日韩字符约 1 token/字，其余约 4 字符/token。

    只是调用前的上界，不是计费依据 —— 供应商返回的 usage 才是。
    """
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    other = max(0, len(text) - cjk)
    return max(1, cjk + other // 4)


def truncate(text: str, max_tokens: int) -> tuple[str, bool]:
    """按 token 预算截断，返回 (文本, 是否截断)。

    截断处不加省略号：模型会把「…」当成原文的一部分照抄。调用方负责说明
    「以下为节选」。
    """
    if max_tokens <= 0:
        return "", bool(text)
    if estimate_tokens(text) <= max_tokens:
        return text, False
    # 中文约 1 字 = 1 token，先按 2 倍字符取，再逐步收敛。
    limit = max(1, max_tokens * 2)
    clipped = text[:limit]
    while estimate_tokens(clipped) > max_tokens and limit > 1:
        limit = max(1, int(limit * 0.8))
        clipped = text[:limit]
    return clipped.rstrip(), True

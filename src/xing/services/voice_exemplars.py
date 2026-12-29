"""范文挑选：从样本正文里挑开篇 / 推进 / 收尾各一段（纯函数，无 IO）。

从 ``voice_service`` 拆出的范文挑选逻辑：限定段落长度、按角色各取一段并保留
可回溯的 ``content_id``。``voice_service`` 以 ``_pick_exemplars`` 别名再导出。
"""

from __future__ import annotations

import re
from uuid import UUID

#: 范文候选长度区间。下限取 DB 约束的 40（再短学不到节奏），上限取 400；
#: 装配时 ``style.context`` 会再截到 260 字，长段不会挤掉整段预算。
EXEMPLAR_MIN = 40
EXEMPLAR_MAX = 400

#: 一句一行的稿件聚合成「整段范文」的目标长度（字）。
#: 半佛这类原文一行一句、段均 34 字：按空行取段只剩一个短句（整库实测只有
#: 2 条 40 字范文），学不到节奏。攒到 ~130 字才是一段有推进的文字。
PASSAGE_TARGET = 130


#: 「这是半佛仙人的第 504 篇原创」这类署名行不是正文，混进范文会把开头带歪。
_BYLINE = re.compile(r"这是半佛仙人的第\s*\d+\s*篇原创")


def _passages(body: str) -> list[str]:
    """把正文切成适合当范文的整段：相邻短行攒到目标长度，原本就长的段落不动。"""
    parts = []
    for raw in re.split(r"\n+", body):
        part = " ".join(raw.split())
        if not part or _BYLINE.search(part):
            continue
        parts.append(part)
    # 开头的短标题行（没有句末标点）不当范文
    while parts and len(parts[0]) <= 25 and not re.search(r"[。！？!?…]", parts[0]):
        parts.pop(0)

    passages: list[str] = []
    buf = ""
    for part in parts:
        if len(part) >= PASSAGE_TARGET:
            if buf:
                passages.append(buf)
                buf = ""
            passages.append(part)
            continue
        if buf and len(buf) + len(part) > PASSAGE_TARGET + 40:
            passages.append(buf)
            buf = part
        else:
            buf = f"{buf} {part}".strip() if buf else part
    if buf:
        passages.append(buf)
    return passages


def pick_exemplars(
    samples: list[tuple[UUID, str]],
) -> list[tuple[str, str, UUID | None]]:
    """从样本里挑开篇 / 推进 / 收尾各一段。挑「最近的合格段落」而不是随机：
    随机范文会让两次重算的档案看起来不像同一个人。

    返回里带 ``content_id``：范文是切片，但出处必须能回溯 —— 用户看到
    「〈开篇〉……」时要能点回原文，版权与审计都靠这个指针。
    """
    opening: tuple[str, UUID] | None = None
    transition: tuple[str, UUID] | None = None
    closing: tuple[str, UUID] | None = None
    for content_id, body in samples:
        passages = [p for p in _passages(body) if EXEMPLAR_MIN <= len(p) <= EXEMPLAR_MAX]
        if not passages:
            continue
        if opening is None:
            opening = (passages[0], content_id)
        if transition is None and len(passages) >= 3:
            transition = (passages[len(passages) // 2], content_id)
        if closing is None and len(passages) >= 2:
            closing = (passages[-1], content_id)
        if opening and transition and closing:
            break

    picked: list[tuple[str, str, UUID | None]] = []
    for role, pair in (("OPENING", opening), ("TRANSITION", transition), ("CLOSING", closing)):
        if pair:
            picked.append((role, pair[0], pair[1]))
    return picked


def _fit(text: str) -> str | None:
    clean = " ".join(text.split())
    if not (EXEMPLAR_MIN <= len(clean) <= EXEMPLAR_MAX):
        return None
    return clean


def _fit_pair(text: str, content_id: UUID) -> tuple[str, UUID] | None:
    clean = _fit(text)
    return (clean, content_id) if clean else None

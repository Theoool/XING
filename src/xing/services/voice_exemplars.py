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
        paragraphs = [p.strip() for p in re.split(r"\n+", body) if p.strip()]
        if not paragraphs:
            continue
        if opening is None:
            opening = _fit_pair(paragraphs[0], content_id)
        if transition is None and len(paragraphs) >= 3:
            transition = _fit_pair(paragraphs[len(paragraphs) // 2], content_id)
        if closing is None and len(paragraphs) >= 2:
            closing = _fit_pair(paragraphs[-1], content_id)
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

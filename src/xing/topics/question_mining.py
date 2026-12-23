"""评论 → 受众问题候选：规则预筛（纯函数，不碰 DB / LLM）。

## 为什么先规则再模型

评论里九成是「哈哈」「学到了」。把整页评论直接喂给模型有两个代价：
一是白花 token，二是模型会「为了凑数」把感叹也提炼成问题。
所以先用**高召回**的规则把「像问题」的评论挑出来（问号 / 疑问词 / 求教词），
再去让模型只做一件它擅长的事：**合并同义问法、去掉反问与调侃、保留原意**。

## 为什么是「高召回」而不是「准」

规则的误报（把「没什么意思」当问题）只是多给模型一条候选，模型会丢；
规则的漏报（把真问题漏掉）则再也找不回来。所以词表只求宽，不求准。

## 去重

按「去掉空白与标点后的小写文本」去重：同一条评论被回复/转发后常有细微标点差异。
保留**先出现的那条**（调用方按赞数倒序取），所以留下来的自然是点赞高的那条。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

#: 「像问题」的触发词——高召回词表（含问号单独判断）。
_QUESTION_MARKERS: tuple[str, ...] = (
    "怎么",
    "怎样",
    "如何",
    "为什么",
    "为啥",
    "咋",
    "凭什么",
    "能不能",
    "可不可以",
    "可以吗",
    "是不是",
    "有没有",
    "要不要",
    "该不该",
    "哪个",
    "哪里",
    "哪种",
    "什么",
    "多少",
    "多久",
    "请问",
    "求教",
    "求解",
    "求助",
    "吗",
    "呢",
)

#: 太短（「怎么？」）或太长（整段复制）都不是一句可回答的受众问题。
MIN_CHARS = 6
MAX_CHARS = 200

#: 一次送模型的候选上限：再多就说明该按作品分批，而不是硬塞上下文。
MAX_CANDIDATES = 60

_WHITESPACE = re.compile(r"\s+")
#: 去空白 + 去标点（中英文）后的小写文本，用作去重键。
_DEDUPE_STRIP = re.compile(r"[\s\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class QuestionCandidate:
    """一条「像问题」的评论候选（**还不是**受众问题，要过模型）。"""

    comment_id: str
    text: str
    like_count: int | None = None


def _clean(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def dedupe_key(text: str) -> str:
    """去掉空白与标点后的小写文本——只差标点的两条评论算同一条。"""
    return _DEDUPE_STRIP.sub("", text).lower()


def looks_like_question(text: str) -> bool:
    """这条评论「像不像一个问题」（高召回）。"""
    cleaned = _clean(text)
    if not (MIN_CHARS <= len(cleaned) <= MAX_CHARS):
        return False
    if not any(ch.isalnum() for ch in cleaned):
        return False
    if "?" in cleaned or "？" in cleaned:
        return True
    return any(marker in cleaned for marker in _QUESTION_MARKERS)


def select_candidates(
    comments: Sequence[tuple[str, str, int | None]],
    *,
    limit: int = MAX_CANDIDATES,
) -> list[QuestionCandidate]:
    """把 ``(comment_id, text, like_count)`` 里像问题的挑出来，按去重键去重。

    调用方按赞数倒序给（库里就是这么排的）——重复时保留先出现的那条。
    返回顺序 = 输入顺序，序号（1 起始）供模型用 ``comment_indexes`` 引用。
    """
    seen: set[str] = set()
    out: list[QuestionCandidate] = []
    for comment_id, text, like_count in comments:
        if not looks_like_question(text):
            continue
        key = dedupe_key(text)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(
            QuestionCandidate(comment_id=comment_id, text=_clean(text), like_count=like_count)
        )
        if len(out) >= limit:
            break
    return out


def render_candidates(candidates: Sequence[QuestionCandidate]) -> str:
    """把候选渲染成给模型看的编号清单（1 起始，与 ``comment_indexes`` 对齐）。"""
    lines: list[str] = []
    for index, candidate in enumerate(candidates, start=1):
        suffix = f"（赞 {candidate.like_count}）" if candidate.like_count is not None else ""
        lines.append(f"{index}. {candidate.text}{suffix}")
    return "\n".join(lines)


__all__ = [
    "MAX_CANDIDATES",
    "MAX_CHARS",
    "MIN_CHARS",
    "QuestionCandidate",
    "dedupe_key",
    "looks_like_question",
    "render_candidates",
    "select_candidates",
]

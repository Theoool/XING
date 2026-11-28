"""把成稿切成「可以单独改的一段」。

## 为什么要切，而不是让模型自己找那一段

「把第三段改得更口语」这种请求，如果只把整篇丢给模型并说「第三段」，它会
自己数段落 —— 数错的时候不会报错，只会安静地改掉另一段。所以这里的切分结果
既用于**界面渲染**（用户点第三段的铅笔）也用于**服务端定位**（只改这一段）。
两边用同一份实现，模型不需要数任何东西。

## 什么算一段

Markdown 空行分隔的块（heading / 段落 / 列表 / 引用 / 代码块 / 表格 / 分隔线）。
三条规则值得单独说：

1. **代码块内部不切**。围栏里的空行是内容，切开会把一段代码拆成两段，
   模型改写其中一段就会产出语法不完整的代码。
2. **标题单独成段**。它不跟下面的正文绑在一起 —— 「这个标题太平」和「这段论证
   要重写」是两个不同的请求，绑起来会让用户改标题时连带改掉正文。
3. **段落记的是原文里的偏移量**（``start`` / ``end``），不是「内容 + 分隔符」。
   偏移量让「只改第三段」成为一次纯字符串拼接：``原文[:start] + 新内容 + 原文[end:]``。
   换成「内容+分隔符再拼回去」的写法，第一个版本的实现就把全文的空行吃掉了
   （``\\n\\n`` 变成 ``\\n``）—— 一个用户看不见、但会让每一版 diff 都变脏的 bug。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

__all__ = [
    "CODE",
    "HEADING",
    "LIST",
    "PARAGRAPH",
    "QUOTE",
    "RULE",
    "Segment",
    "TABLE",
    "replace",
    "segment_hash",
    "split",
    "verify",
]

#: 段落类型。前端按它决定渲染方式（标题不加缩进、代码块用等宽字体）。
HEADING = "heading"
PARAGRAPH = "paragraph"
LIST = "list"
QUOTE = "quote"
CODE = "code"
TABLE = "table"
RULE = "rule"

_FENCE = ("```", "~~~")


@dataclass(frozen=True, slots=True)
class Segment:
    """一段。

    ``text``  块内容（去掉块尾换行），用来渲染与算 ``hash``。
    ``start`` / ``end``  ``text`` 在原文里的偏移。改写时按偏移拼接，不做任何
              重排，所以「只改这一段」在字节层面是可验证的。
    ``hash``  ``text`` 的短摘要。前端把它回传，服务端据此确认「你改的是我看到
              的那一段」—— 否则别人刚存了新版本时，会按旧坐标改错段。
    """

    index: int
    kind: str
    text: str
    start: int
    end: int
    hash: str


def segment_hash(text: str) -> str:
    """段落的指纹。16 位十六进制足够：它防的是「版本对不上」，不是攻击。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _kind(text: str) -> str:
    head = text.lstrip()
    if head.startswith("#"):
        return HEADING
    if head.startswith(">"):
        return QUOTE
    if head.startswith(_FENCE):
        return CODE
    if head.startswith("|"):
        return TABLE
    if head.startswith(("- ", "* ", "+ ")) or _looks_ordered(head):
        return LIST
    bare = head.strip()
    if len(bare) >= 3 and set(bare) <= {"-", "*", "_"}:
        return RULE
    return PARAGRAPH


def _looks_ordered(text: str) -> bool:
    """``1. `` / ``1) `` 开头。只看前 4 个字符，不做完整 Markdown 解析。"""
    head = text[:4]
    return head[:1].isdigit() and head[1:3] in (". ", ") ")


def split(markdown: str) -> list[Segment]:
    """按空行切块。围栏代码块内部的空行不算分隔。"""
    if not markdown.strip():
        return []

    lines = markdown.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))

    segments: list[Segment] = []

    def emit(start_line: int, end_line: int) -> None:
        begin = offsets[start_line]
        stop = offsets[end_line + 1]
        text = markdown[begin:stop].rstrip()
        if not text.strip():
            return
        segments.append(
            Segment(
                index=len(segments),
                kind=_kind(text),
                text=text,
                start=begin,
                end=begin + len(text),
                hash=segment_hash(text),
            )
        )

    open_at: int | None = None
    in_fence = False
    fence = ""

    for number, line in enumerate(lines):
        stripped = line.strip()

        if stripped.startswith(_FENCE):
            marker = stripped[:3]
            if not in_fence:
                in_fence, fence = True, marker
            elif marker == fence:
                in_fence, fence = False, ""
            if open_at is None:
                open_at = number
            continue

        if in_fence:
            if open_at is None:
                open_at = number
            continue

        if stripped == "":
            if open_at is not None:
                emit(open_at, number - 1)
                open_at = None
            continue

        if open_at is None:
            open_at = number

    if open_at is not None:
        emit(open_at, len(lines) - 1)

    return segments


def verify(markdown: str, segments: list[Segment]) -> bool:
    """切分结果是否与原文自洽：每段的 ``text`` 就是原文里那一段，且不重叠不越界。

    这是切分器唯一的正确性断言。它挡的不是「切得对不对」（那没有唯一答案），
    而是「切出来的东西拼不回原文」—— 后者会让每次改写都顺手改掉排版。
    """
    cursor = 0
    for segment in segments:
        if segment.start < cursor or segment.end > len(markdown):
            return False
        if markdown[segment.start : segment.end] != segment.text:
            return False
        if segment.end < segment.start:
            return False
        cursor = segment.end
    return True


def replace(markdown: str, index: int, text: str, *, expect_hash: str | None = None) -> str:
    """把第 ``index`` 段换成 ``text``，其余字符一律不动。

    三道检查都在这里，而不是交给调用方：

    1. ``index`` 越界 → ``IndexError``；
    2. ``expect_hash`` 不匹配 → ``ValueError``（用户看的那一版已经变了）；
    3. 换完之后**重新切分**，断言段数不变、非目标段 hash 全等。

    第 3 条是最后一道防线。前两条防的是「改错段」，它防的是「改对了段却动了
    别处」—— 比如新文本里带了空行，把原来的 3 段变成 4 段，后面所有段的坐标
    集体错位一次。这种错误在界面上表现为「我改第三段，第七段也变了」，
    事后极难复现。
    """
    segments = split(markdown)
    if not 0 <= index < len(segments):
        raise IndexError(f"段落下标越界: {index} / {len(segments)}")

    target = segments[index]
    if expect_hash is not None and target.hash != expect_hash:
        raise ValueError(f"段落已变化（期望 {expect_hash}，实际 {target.hash}）")

    rewritten = text.strip()
    if not rewritten:
        raise ValueError("改写结果为空")

    merged = markdown[: target.start] + rewritten + markdown[target.end :]

    recheck = split(merged)
    if len(recheck) != len(segments):
        raise ValueError(f"改写改变了段数：{len(segments)} -> {len(recheck)}")
    for segment in recheck:
        if segment.index == index:
            continue
        if segment.hash != segments[segment.index].hash:
            raise ValueError(f"改写污染了第 {segment.index} 段")

    return merged

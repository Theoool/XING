"""把一句话读成一个动作。

## 为什么是规则，不是再一次模型调用

对话本身已经要等一次生成（几百毫秒到几秒）。再叠一次分类调用，用户每说一句
都要等两轮 —— 而绝大多数「改这里」的说法是有固定形状的：一个动作词 + 一个目标
（第 N 段 / 整篇 / 开头）。规则在这里比模型更准、更快，而且**可解释**：
用户问「为什么它没改」时，我们能指着某条正则说清楚，而模型分类只能给出一个
无法复现的标签。

规则不命中的一律当聊天。这不是保守，而是正确的默认：聊天不花钱、不产出版本、
不会改错东西。宁可让用户再点一次按钮，也不要让「这个改法怎么样？」把文章改掉。

## 为什么问号一律降级

「你觉得第三段改短一点好吗？」和「把第三段改短」共享全部关键词，区别只在语气。
中文里这个区别几乎完全由句尾承担，所以带问号的一律不进动作 —— 它是在讨论，
不是在下指令。真想让改的用户不会写问号。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: 动作类型。与前端 ``metadata.action.kind`` 一一对应。
REVISE_DOCUMENT = "REVISE_DOCUMENT"
REWRITE_SEGMENT = "REWRITE_SEGMENT"

#: 句子里出现这些词，说明它在要求「动文字」。
_EDIT_VERBS = (
    "改",
    "重写",
    "润色",
    "调整",
    "删",
    "去掉",
    "拿掉",
    "缩",
    "压缩",
    "精简",
    "扩",
    "展开",
    "加长",
    "补",
    "换成",
    "替换",
    "拆",
    "合并",
    "重来",
    "优化",
    "打磨",
)

#: 指「整篇」的说法。
_WHOLE_WORDS = ("整篇", "全文", "通篇", "全篇", "整体", "整段文章", "整篇文章")

#: 指「某个部位」的说法。整篇改写同样能处理，只是指令里已经指明了落点。
_PART_WORDS = ("开头", "结尾", "标题", "首段", "末段", "导语", "小标题", "开头段", "结尾段")

#: 带这些说明是在提问 / 商量，不是在要求执行。
_DOUBT_MARKS = ("？", "?", "吗", "呢", "好不好", "行不行", "怎么样", "如何", "是否")

_SEGMENT = re.compile(r"第\s*([0-9]+|[零一二两三四五六七八九十]{1,3})\s*(?:个?自然段|段|小节|节)")

_CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}


@dataclass(frozen=True)
class Action:
    """一句话被读成的动作。

    ``instruction`` 保留原句而不是抽出「改短」这样的动词短语：改写模型需要的是
    完整语境（「把第三段改短，保留那个例子」），抽干之后反而要它猜。

    ``segment_index`` 是用户口中的「第 N 段」（1 起，跳过标题），只有自然语言
    解析会填它。``explicit_index`` 是客户端已经定位好的切分下标（0 起），
    当用户在正文里点了某一段时由请求带上来 —— 那条路不需要再数一遍段落。
    """

    kind: str
    instruction: str
    segment_index: int | None = None
    explicit_index: int | None = None

    def describe(self, ordinal: int | None = None) -> str:
        """给用户看的一句话。不承诺结果，只说已经排上了什么。"""
        shown = ordinal if ordinal is not None else self.segment_index
        if self.kind == REWRITE_SEGMENT and shown is not None:
            return f"好，正在改第 {shown} 段。改完存成新版本，旧版留着。"
        return "好，正在按你说的改整篇。改完存成新版本，旧版留着。"


def parse(prompt: str) -> Action | None:
    """把一句话读成动作；读不出来返回 ``None``（按聊天处理）。"""
    text = prompt.strip()
    if not text or len(text) > 400:
        return None
    if any(mark in text for mark in _DOUBT_MARKS):
        return None
    if not any(verb in text for verb in _EDIT_VERBS):
        return None

    segment = _segment_index(text)
    if segment is not None:
        return Action(kind=REWRITE_SEGMENT, instruction=text, segment_index=segment)

    if any(word in text for word in _WHOLE_WORDS) or any(word in text for word in _PART_WORDS):
        return Action(kind=REVISE_DOCUMENT, instruction=text)

    # 有动作词、但没说改哪儿（「再改改」「太啰嗦了，改一下」）：按整篇处理，
    # 让改写模型自己判断落点。这比要求用户复述一遍「整篇」更像人。
    return Action(kind=REVISE_DOCUMENT, instruction=text)


def _segment_index(text: str) -> int | None:
    match = _SEGMENT.search(text)
    if match is None:
        return None
    value = _to_int(match.group(1))
    # 0 段和 999 段都是明确的错，交给服务端按「当前段数」校验 —— 这里只挡掉
    # 解析出来的荒谬值，免得把错误推到一个更远的地方。
    if value is None or value < 1 or value > 200:
        return None
    return value


def _to_int(raw: str) -> int | None:
    if raw.isdigit():
        return int(raw)
    if raw == "十":
        return 10
    if "十" in raw:
        left, _, right = raw.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(raw) == 1:
        return _CN_DIGITS.get(raw)
    return None


__all__ = ["Action", "REVISE_DOCUMENT", "REWRITE_SEGMENT", "parse"]

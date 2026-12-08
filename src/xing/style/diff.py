"""把「用户改了什么」判成可学的信号。

## 为什么必须分类，不能直接学

用户的一次修改里至少混着六种意图：改错别字、补事实、调逻辑、换平台格式、
改语气、纯粹手痒。只有后两种该进风格模型。把六种一起学，等于把「他补了一个
数字」记成「他喜欢短句」。

## 为什么分类是确定性的

一次分类调用一个模型，代价不高，但**不可复现**：同一对句子今天判 VOICE、
明天判 FACT，反馈池里就出现了两种标签，消费时只能取交集，样本白白减半。
这里全部用可测的量（字符相似度、标点差、人称变化、段数变化）判，判不出就
老实给 ``UNKNOWN`` 并降置信度 —— 让它在 ``PENDING`` 里等人看，而不是猜。

代价是「改得巧妙」的编辑会被漏判。漏判只是少一条样本，误判是学错一个习惯，
两者的代价不对称。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

#: 只看标点与空白时是否相同 —— 用来判「平台格式调整」。
_PUNCT_ONLY = re.compile(r"[\s，。！？；：、\u201c\u201d\u2018\u2019（）()【】\[\]—…·,.!?;:]")

_DIGIT = re.compile(r"\d")
_FIRST_PERSON = ("我", "我们", "咱们")
_SECOND_PERSON = ("你", "你们")
_ABSOLUTE = ("一定", "必然", "肯定", "绝对", "从来", "永远", "根本", "毫无疑问")
_ABSTRACT = ("进行", "实现", "推动", "赋能", "提升", "助力", "打造", "构建")


@dataclass(frozen=True, slots=True)
class EditSignal:
    """一条待入库的反馈事件。字段与 ``style_feedback_events`` 一一对应。"""

    edit_type: str
    scope: str
    signal: str
    confidence: float
    before_text: str
    after_text: str
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def learnable(self) -> bool:
        """只有 VOICE / TONE 直接进学习；其余靠批次规则决定，这里不拦。"""
        return self.edit_type in ("VOICE", "TONE")


def classify(before: str, after: str) -> EditSignal | None:
    """判一对改动。完全相同时返回 ``None``（调用方不该记事件）。"""
    left = (before or "").strip()
    right = (after or "").strip()
    if not left or not right or left == right:
        return None

    if _PUNCT_ONLY.sub("", left) == _PUNCT_ONLY.sub("", right):
        return EditSignal(
            "PLATFORM",
            "document",
            "platform_formatting",
            0.95,
            left,
            right,
            {"reason": "只动了标点与空白"},
        )

    ratio = _ratio(left, right)

    # 段数变了但句子集合没大变：这是在重排结构，不是在换说法。
    if _paragraphs(left) != _paragraphs(right) and ratio >= 0.6:
        return EditSignal(
            "STRUCTURE",
            "document",
            "reorganize_paragraphs",
            0.7,
            left,
            right,
            {"ratio": round(ratio, 3), "paragraphs": (_paragraphs(left), _paragraphs(right))},
        )

    # 数字变了：极大概率是补正事实。这类改动**不能**学语气，否则模型会学着
    # 往正文里塞数字。
    if _digits(left) != _digits(right):
        return EditSignal(
            "FACT",
            "sentence",
            "correct_fact",
            0.75,
            left,
            right,
            {"reason": "数字集合发生变化", "ratio": round(ratio, 3)},
        )

    # 长度变化过大：增删段落，不是在改表达。判据要有绝对量兜底 ——
    # 一句话从 14 字改到 31 字，相对变化 55%，但那正是「改说法」的典型样子。
    if ratio < 0.2 or (abs(len(right) - len(left)) > 120 and _length_ratio(left, right) > 0.5):
        return EditSignal(
            "CONTENT",
            _scope_of(left, right),
            "add_or_remove_content",
            0.7,
            left,
            right,
            {"ratio": round(ratio, 3)},
        )

    # 「像不像一次改写」的门槛取决于文本长度：长段落改写会保留大部分字词，
    # 短句改写（「AI 正在改变行业」→「AI 已经开始改变我们生产内容的方式」）
    # 的字符相似度天然低到 0.35。用同一个阈值判两者，短句会被判成 UNKNOWN。
    floor = 0.25 if min(len(left), len(right)) <= 60 else 0.45
    if ratio < floor:
        return EditSignal(
            "UNKNOWN",
            _scope_of(left, right),
            "unclassified",
            0.4,
            left,
            right,
            {"ratio": round(ratio, 3), "reason": "相似度落在无法判定的区间"},
        )

    tone_change = _tone_shift(left, right)
    signal = _voice_signal(left, right)
    if tone_change:
        # TONE 的 signal 必须是语气方向（soften / harden / address_reader ...），
        # 不能复用 VOICE 的措辞判断：否则事件表里所有语气修改都叫
        # ``wording_preference``，消费时看不出他到底想更软还是更硬。
        return EditSignal(
            "TONE",
            _scope_of(left, right),
            tone_change,
            0.7,
            left,
            right,
            {"ratio": round(ratio, 3), "tone": tone_change},
        )
    return EditSignal(
        "VOICE",
        _scope_of(left, right),
        signal,
        0.85,
        left,
        right,
        {"ratio": round(ratio, 3)},
    )


def _voice_signal(before: str, after: str) -> str:
    if _count(before, _FIRST_PERSON) < _count(after, _FIRST_PERSON):
        return "add_first_person"
    if _count(before, _FIRST_PERSON) > _count(after, _FIRST_PERSON):
        return "remove_first_person"
    if _count(before, _ABSTRACT) > _count(after, _ABSTRACT):
        return "prefer_concrete_expression"
    if len(_digits(after)) > len(_digits(before)):
        return "prefer_concrete_expression"
    if _mean_sentence(after) < _mean_sentence(before) * 0.8:
        return "prefer_shorter_sentences"
    if _mean_sentence(after) > _mean_sentence(before) * 1.25:
        return "prefer_longer_explanations"
    return "wording_preference"


def _tone_shift(before: str, after: str) -> str | None:
    """语气变化：人称、程度副词、感叹号。返回变化方向，无变化返回 None。"""
    if _count(before, _SECOND_PERSON) != _count(after, _SECOND_PERSON):
        return "address_reader"
    if _count(before, _ABSOLUTE) > _count(after, _ABSOLUTE):
        return "soften"
    if _count(before, _ABSOLUTE) < _count(after, _ABSOLUTE):
        return "harden"
    if before.count("！") > after.count("！"):
        return "calm_down"
    if before.count("！") < after.count("！"):
        return "amp_up"
    return None


def _scope_of(before: str, after: str) -> str:
    if _paragraphs(before) != _paragraphs(after):
        return "paragraph"
    return "sentence"


def _ratio(left: str, right: str) -> float:
    return SequenceMatcher(None, left, right).ratio()


def _length_ratio(left: str, right: str) -> float:
    base = max(len(left), 1)
    return abs(len(right) - len(left)) / base


def _paragraphs(text: str) -> int:
    return len([p for p in re.split(r"\n\s*\n", text) if p.strip()])


def _digits(text: str) -> list[str]:
    return re.findall(r"\d+(?:\.\d+)?%?", text)


def _count(text: str, words: tuple[str, ...]) -> int:
    return sum(text.count(w) for w in words)


def _mean_sentence(text: str) -> float:
    parts = [p for p in re.split(r"[。！？!?\n]+", text) if p.strip()]
    if not parts:
        return 0.0
    return sum(len(p.strip()) for p in parts) / len(parts)


__all__ = ["EditSignal", "classify"]

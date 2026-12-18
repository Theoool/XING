"""结构签名的纯函数契约：小标题、段落节律、首尾功能、相似度。"""

from __future__ import annotations

from xing.style import shape

STRUCTURED = """## 一、为什么没人认账

签字不是技术判断，是责任转嫁。团队把责任分散到流程里，谁都可以说这不是我的决定。

## 二、流程怎样稀释责任

流程越长，签字的人越多，负责的人越少。最后没有人能说清是谁拍的板。

## 三、怎么办

把决策权还给签字的人。谁签字，谁就要能看见全部事实。"""

SAME_SHAPE = """## 一、为什么没人相信

道歉不是态度问题，是成本问题。团队把错误藏进流程里，谁都可以说这不是我的锅。

## 二、流程怎样吃掉责任

流程越细，签字越多，敢负责的人越少。最后没有人说得清是谁下的决定。

## 三、怎么办

把决定权还给做事的人。谁决定，谁就要能看见全部事实。"""

SCENE_STORY = (
    "上周去医院，父亲把水杯放回了床头，什么也没说。"
    "\n\n护工来了以后，他不再伸手，开始等别人安排。"
    "\n\n再后来我坐在走廊里想，人老了最先交出去的，是不是那点自尊。"
)


def test_signature_is_deterministic() -> None:
    assert shape.signature(STRUCTURED) == shape.signature(STRUCTURED)


def test_headings_and_paragraph_kinds() -> None:
    sig = shape.signature(STRUCTURED)
    assert sig["headings"] == ["一、为什么没人认账", "二、流程怎样稀释责任", "三、怎么办"]
    assert len(sig["paragraph_kinds"]) == 3
    assert set(sig["paragraph_kinds"]) <= {"S", "M", "L"}


def test_opening_and_closing_kinds() -> None:
    assert shape.opening_kind(STRUCTURED) == "JUDGMENT"
    assert shape.opening_kind(SCENE_STORY) == "SCENE"
    assert shape.opening_kind("为什么我们总在同一个坑里跌倒？\n\n因为没人复盘。") == "QUESTION"
    assert shape.opening_kind("2026 年营收增长 30%。\n\n这不是虚的。") == "DATA"
    assert shape.closing_kind("所以事情就这样了？") == "QUESTION"
    assert shape.closing_kind("你怎么看，评论区聊聊。") == "CALL"
    assert shape.closing_kind("所以最后大家都散了。") == "CLOSURE"


def test_same_structure_different_words_scores_higher() -> None:
    a = shape.signature(STRUCTURED)
    similar = shape.similarity(a, shape.signature(SAME_SHAPE))
    different = shape.similarity(a, shape.signature(SCENE_STORY))
    assert similar > different + 0.1
    assert similar >= 0.5


def test_identical_signature_is_one() -> None:
    sig = shape.signature(STRUCTURED)
    assert shape.similarity(sig, sig) == 1.0


def test_shared_headings_lists_copied_subheads() -> None:
    copied = STRUCTURED.replace("把决策权还给签字的人", "把决定权还给签字的人")
    assert shape.shared_headings(shape.signature(STRUCTURED), shape.signature(copied)) == [
        "一、为什么没人认账",
        "二、流程怎样稀释责任",
        "三、怎么办",
    ]


def test_unsegmented_text_gets_pseudo_paragraphs() -> None:
    body = "".join(
        f"这是第{i}句本来就带着标点的句子，写得长一点好让累积更快到阈值。"
        for i in range(1, 21)
    )
    kinds = shape.paragraph_kinds(body)
    assert len(kinds) >= 4

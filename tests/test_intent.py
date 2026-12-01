"""一句话怎么被读成动作。

这组测试守的是**误判的两个方向**：

- 该改的没改（说「把第二段改短」却只回了段建议）—— 用户上次的原话就是
  「整个工作流没有连通」；
- 不该改的改了（「你觉得第二段改短好吗？」把文章动了）—— 这比前者更糟：
  用户的稿子被改，且他只是在问意见。

所以下面一半用例是断言「不要动」。
"""

from __future__ import annotations

import pytest

from xing.content import intent


@pytest.mark.parametrize(
    ("prompt", "ordinal"),
    [
        ("把第三段改短", 3),
        ("第 2 段太长了，压缩一下", 2),
        ("改一下第二段", 2),
        ("第十二段重写", 12),
        ("把最后一个自然段删掉", None),
        ("第一段补一点数据", 1),
    ],
)
def test_reads_a_segment_instruction(prompt: str, ordinal: int | None) -> None:
    action = intent.parse(prompt)
    assert action is not None, prompt
    if ordinal is None:
        # 「最后一个自然段」没有序号：落到整篇改写，由模型按部位自己找。
        assert action.kind == intent.REVISE_DOCUMENT
    else:
        assert action.kind == intent.REWRITE_SEGMENT
        assert action.segment_index == ordinal


@pytest.mark.parametrize(
    "prompt",
    [
        "整篇太长了，压缩一下",
        "全文重写一版，语气更硬一些",
        "开头改得更直接",
        "标题换成更具体的",
        "整体再打磨打磨",
        "改改吧",
    ],
)
def test_reads_a_document_instruction(prompt: str) -> None:
    action = intent.parse(prompt)
    assert action is not None, prompt
    assert action.kind == intent.REVISE_DOCUMENT
    assert action.instruction == prompt


@pytest.mark.parametrize(
    "prompt",
    [
        # 问号 / 商量语气：在讨论，不是在下面指令。误改的代价远大于多问一句。
        "你觉得第三段改短一点好吗？",
        "第二段是不是太长了？",
        "开头这样改行不行呢",
        "整篇改成这个方向怎么样",
        # 没有动作词。
        "第三段写得挺好的",
        "这篇的逻辑我有点担心",
        "我想写一篇讲定价的文章",
        "今天先到这吧",
        # 空与超长：不猜。
        "",
        "改" * 500,
    ],
)
def test_leaves_questions_alone(prompt: str) -> None:
    assert intent.parse(prompt) is None


def test_segment_ordinal_is_reported_back_to_the_user() -> None:
    action = intent.parse("把第三段改短")
    assert action is not None
    assert "第 3 段" in action.describe()

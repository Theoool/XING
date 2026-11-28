"""切分的纯函数测试：不碰数据库，也不调模型。

切分是「静默错误」的高发区：切坏了不会报错，只会在检索时返回半句话。
所以这里测的不是「能跑」，而是四条不变量：

- 每一块的 token 数不超过上限（上界失守 = 供应商 400）；
- 相邻块有重叠（没有重叠 = 跨块的句子被切碎）；
- 中文按句读切，不是硬切 512 字（硬切 = 引用时句子不完整）；
- 顺序与内容不丢（``seq`` 连续、拼回去覆盖原文）。
"""

from __future__ import annotations

import pytest

from xing.knowledge import chunker
from xing.knowledge.chunker import (
    CHUNK_TOKENS,
    TooManyChunks,
    estimate_tokens,
    split_text,
)

PARAGRAPH = (
    "定价不是成本加成。用户在比较的时候，比的不是你的成本，而是「不买你会怎样」。"
    "这句话听起来像口号，但它决定了报价时该看什么，也决定了降价为什么常常没用。\n\n"
)


def test_estimate_tokens_counts_cjk_by_character_not_by_bytes() -> None:
    """中文一个字算一个 token，不是三个（字节）也不是四个（BPE 的英文口径）。"""
    assert estimate_tokens("中文") == 2
    # 英文按 4 字符 1 token 的常见口径，向上取整 —— 宁可高估
    assert estimate_tokens("abcdefgh") == 2
    assert estimate_tokens("abc") == 1
    assert estimate_tokens("") == 0
    # 空白不计：分词器不会把缩进各算一个 token
    assert estimate_tokens("  \n\n  ") == 0


def test_short_text_is_one_chunk() -> None:
    chunks = split_text("只有一句话。")
    assert len(chunks) == 1
    assert chunks[0].seq == 0
    assert chunks[0].content == "只有一句话。"
    assert chunks[0].token_count == estimate_tokens("只有一句话。")


def test_blank_text_yields_nothing() -> None:
    """空白文本不产生空块 —— 空块会让向量化白花一次调用，还会污染检索。"""
    assert split_text("") == []
    assert split_text("   \n\n\t ") == []


def test_hundred_thousand_chars_are_all_under_the_limit() -> None:
    """验收里那条「10 万字」：全部切完，每块都不超上限，且没有空块。"""
    text = PARAGRAPH * 1400
    assert len(text) > 100_000

    chunks = split_text(text)

    assert len(chunks) > 100
    assert all(chunk.token_count <= CHUNK_TOKENS for chunk in chunks)
    assert all(chunk.content.strip() for chunk in chunks)
    assert [chunk.seq for chunk in chunks] == list(range(len(chunks)))


def test_neighbouring_chunks_overlap() -> None:
    """重叠是刻意的：跨块的那句话在下一块里还有上下文，引得出完整意思。"""
    chunks = split_text(PARAGRAPH * 40)
    assert len(chunks) > 1

    overlapped = 0
    for previous, current in zip(chunks, chunks[1:], strict=False):
        tail = previous.content[-20:]
        if tail in current.content:
            overlapped += 1
    # 不是每一对都能对上（重叠按句对齐），但绝大多数应该对上
    assert overlapped >= len(chunks) - 2


def test_chinese_is_split_on_sentence_boundaries() -> None:
    """中文按句号切开，不是按字数硬切。

    硬切的典型症状：一块的开头是「们比较的时候……」，即一个词被从中间切开。
    这里断言绝大多数块以句读结尾 —— 只有最后一块可以例外。
    """
    chunks = split_text(PARAGRAPH * 60)
    endings = ("。", "！", "？", "」", "\n")
    clean = sum(1 for chunk in chunks[:-1] if chunk.content.endswith(endings))
    assert clean >= len(chunks) - 2


def test_no_content_is_lost() -> None:
    """所有块的正文连起来必须覆盖原文的每一个句子。

    切分器允许在分隔符处丢空白，但不允许丢字 —— 丢字意味着某条知识
    在检索里根本不存在，而且没有任何报错。
    """
    sentences = [f"第{index:02d}条判断，这一句必须能被找到。" for index in range(200)]
    text = "".join(sentences)
    joined = "".join(chunk.content for chunk in split_text(text))
    for sentence in sentences:
        assert sentence in joined


def test_overlap_must_be_smaller_than_chunk_size() -> None:
    """重叠 ≥ 块大小时切分器会原地踏步。宁可早失败，也不要转成死循环。"""
    with pytest.raises(ValueError):
        split_text("内容" * 100, max_tokens=16, overlap=16)


def test_absurdly_large_input_is_rejected_instead_of_hammering_the_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """超过块数上限就拒绝：否则一次上传会变成几千次向量化调用。

    把上限临时改小，而不是真的造一份两百万字的文本 —— 那要多花七秒，
    而这条断言要验证的是「越界会被拦」，不是「切两百万字要多久」。
    """
    monkeypatch.setattr(chunker, "MAX_CHUNKS", 5)

    with pytest.raises(TooManyChunks):
        split_text("内容。" * 50, max_tokens=8, overlap=0)

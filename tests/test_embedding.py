"""向量化这一层的契约测试：不碰数据库。

两条不变量，都是「错了不会报错，只会悄悄错」的那种：

1. **stub 的向量必须确定性、非零、维度正确。** 不确定性会让「重跑会不会改变
   检索结果」永远说不清；零向量在 pgvector 里让余弦距离变成 NaN，排序静默错乱。
2. **条数与维度必须在写库之前校验。** 供应商不回传 id，顺序是唯一能把向量与
   文本对上的信息；错位写进去照样能检索，只是结果与问题无关。
"""

from __future__ import annotations

import asyncio
import math

import pytest

from xing.llm import task_runtime as runtime
from xing.llm.provider import StubProvider, _pseudo_vector
from xing.llm.task_embed_io import EmbedInvalid, check_vectors


def test_stub_vector_is_deterministic_and_normalised() -> None:
    first = _pseudo_vector("定价不是成本加成", 1024)
    second = _pseudo_vector("定价不是成本加成", 1024)

    assert first == second
    assert len(first) == 1024
    # 单位长度：余弦距离落在 [0, 2]，不会因为模长差异把排序带偏
    assert math.isclose(math.sqrt(sum(value * value for value in first)), 1.0, rel_tol=1e-9)
    # 非零是硬要求：零向量在 pgvector 里让距离变成 NaN
    assert any(value != 0.0 for value in first)


def test_different_texts_get_different_vectors() -> None:
    assert _pseudo_vector("甲", 64) != _pseudo_vector("乙", 64)


def test_stub_embed_keeps_input_order_and_counts_chars_as_tokens() -> None:
    texts = ["第一段", "第二段", "第三段"]
    response = asyncio.run(
        StubProvider().embed(model="text-embedding-v3", texts=texts, dimensions=16)
    )

    assert len(response.vectors) == len(texts)
    assert response.vectors[0] == _pseudo_vector(texts[0], 16)
    assert {len(vector) for vector in response.vectors} == {16}
    # 字符数是 token 数的上界 —— 预留额因此仍是上界
    assert response.input_tokens == sum(len(text) for text in texts)


def test_count_mismatch_is_rejected() -> None:
    with pytest.raises(EmbedInvalid):
        check_vectors([[0.1] * 1024], expected=2, dimensions=1024)


def test_wrong_dimension_is_rejected() -> None:
    """维度错了要重算全量，所以必须在这里失败，而不是等数据库报错。"""
    with pytest.raises(EmbedInvalid):
        check_vectors([[0.1] * 768], expected=1, dimensions=1024)


def test_non_finite_values_are_rejected() -> None:
    broken = [0.1] * 1023 + [float("nan")]
    with pytest.raises(EmbedInvalid):
        check_vectors([broken], expected=1, dimensions=1024)


def test_empty_batch_makes_no_call() -> None:
    """空批次不该产生一次「花了钱但什么都没做」的调用。"""
    # 传一个不存在的 run_id：如果真的发起调用，这里会立刻报 run 不存在。
    assert asyncio.run(runtime.embed_texts(__import__("uuid").uuid4(), texts=[])) == []

"""批量向量化：把一个资产的所有块变成向量。

只做三件事，每件都有一个「不做就会错」的理由：

1. **按 ``settings.embedding_batch`` 分批。** 这是模型的硬限制
   （``text-embedding-v3`` 单次最多 10 行），不是性能调优。发超了供应商直接
   400，而且只说「超出最大行数」—— 在调用方看不到这条规则时，这个错会
   在第一次上传大文件时才出现。
2. **向量与块按顺序拼回去。** 供应商不回传 id，顺序是唯一的对应关系。
   ``runtime.embed_texts`` 已经校验每一批的条数与维度；这里只负责不让批次
   之间错位。
3. **失败就让整次失败。** 不做「尽量多写几个块」的部分成功：写进去一半的
   文档在检索里看起来是「有这份资料」，而实际上后半段永远查不到。
   宁可让任务重试，也不要留一份看起来成功的残缺索引。

关于重试代价：一次上传约 200 个块 = 20 次调用，全文重算约几分钱。为了省这几分钱
去做「断点续传」的记账，会让这段代码多出一种状态（写到第几批了）需要与重试逻辑
对齐 —— 那是拿确定性的正确换不确定的省钱。
"""

from __future__ import annotations

from collections.abc import Iterator
from uuid import UUID

from xing.agents import runtime
from xing.core.config import settings
from xing.knowledge.chunker import Chunk


def _batches(items: list[Chunk], size: int) -> Iterator[list[Chunk]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


async def embed_texts_batched(run_id: UUID, texts: list[str]) -> list[list[float]]:
    """把任意一组文本分批向量化，返回顺序一致的向量。

    分批是模型的硬限制（``settings.embedding_batch``），不是调优。原来这段
    逻辑长在 ``embed_chunks`` 里，创意出题（``creative/ideas.py``）也要用 ——
    复制一份意味着两个地方会各自漂移出一个更小的批次，而只有超限的那天才会
    发现，且报的是供应商的 400。
    """
    if not texts:
        return []

    batch_size = max(1, settings.embedding_batch)
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        # 每批一次 ``llm_calls``：明细粒度对齐计费粒度，重试时才知道哪批白付了。
        vectors.extend(await runtime.embed_texts(run_id, texts=texts[start : start + batch_size]))

    if len(vectors) != len(texts):
        # runtime 逐批校验过条数，这里是「批次拼装」这一层的自检：
        # 出错意味着上面的 extend 逻辑有问题，不能让它带着错位写进库。
        raise runtime.EmbedInvalid(f"向量总数 {len(vectors)} 与文本数 {len(texts)} 不一致")
    return vectors


async def embed_chunks(run_id: UUID, chunks: list[Chunk]) -> list[list[float]]:
    """返回与 ``chunks`` 一一对应的向量列表。"""
    return await embed_texts_batched(run_id, [item.content for item in chunks])


__all__ = ["embed_chunks", "embed_texts_batched"]

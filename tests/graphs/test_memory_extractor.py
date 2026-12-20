from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.memory_extractor import GRAPH, MemoryBatch, extract_memory_batch


async def test_extract_memory_batch_node() -> None:
    out = await extract_memory_batch({"events": "活动"}, fake_runtime())
    assert isinstance(out["batch"], MemoryBatch)


async def test_memory_extractor_graph() -> None:
    out = await GRAPH.ainvoke({"events": "活动"}, context=stub_context())
    assert MemoryBatch.model_validate(out["batch"])

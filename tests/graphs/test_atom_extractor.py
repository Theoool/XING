from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.atom_extractor import GRAPH, AtomBatch, extract_atom_batch

STATE = {"header": "标题", "body": "stub 正文"}


async def test_extract_atom_batch_node() -> None:
    out = await extract_atom_batch(STATE, fake_runtime())
    assert isinstance(out["batch"], AtomBatch)


async def test_atom_extractor_graph() -> None:
    out = await GRAPH.ainvoke(STATE, context=stub_context())
    assert AtomBatch.model_validate(out["batch"])

from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.signal_miner import GRAPH, SignalBatch, mine_signal_candidates

STATE = {"context": "会话", "atoms": "材料", "carry": ""}


async def test_mine_signal_candidates_node() -> None:
    out = await mine_signal_candidates(STATE, fake_runtime())
    assert isinstance(out["batch"], SignalBatch)


async def test_signal_miner_graph() -> None:
    out = await GRAPH.ainvoke(STATE, context=stub_context())
    assert SignalBatch.model_validate(out["batch"])

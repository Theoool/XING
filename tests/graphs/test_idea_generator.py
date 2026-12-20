from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.idea_generator import GRAPH, IdeaBatch, generate_ideas

STATE = {"context": "会话", "signals": "信号", "rejected": "", "carry": ""}


async def test_generate_ideas_node() -> None:
    out = await generate_ideas(STATE, fake_runtime())
    assert isinstance(out["batch"], IdeaBatch)


async def test_idea_generator_graph() -> None:
    out = await GRAPH.ainvoke(STATE, context=stub_context())
    assert IdeaBatch.model_validate(out["batch"])

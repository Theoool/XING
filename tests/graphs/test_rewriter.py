from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.rewriter import GRAPH, RewriteDraft, rewrite_text

STATE = {
    "mode": "content",
    "position": "整篇",
    "instruction": "更短",
    "brief": "",
    "style": "",
    "evidence": "",
    "body": "原文",
}


async def test_rewrite_text_node() -> None:
    out = await rewrite_text(STATE, fake_runtime())
    assert isinstance(out["draft"], RewriteDraft)


async def test_rewriter_graph() -> None:
    out = await GRAPH.ainvoke(STATE, context=stub_context())
    assert RewriteDraft.model_validate(out["draft"])

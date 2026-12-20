from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.scorer import GRAPH, TopicScores, score_candidates


async def test_score_candidates_node() -> None:
    state = {"candidates": [{"id": "t1", "title": "标题", "brief": {}}], "strategy": None}
    out = await score_candidates(state, fake_runtime())
    assert isinstance(out["scores"], TopicScores)


async def test_scorer_graph() -> None:
    state = {"candidates": [{"id": "t1", "title": "标题", "brief": {}}], "strategy": None}
    out = await GRAPH.ainvoke(state, context=stub_context())
    assert TopicScores.model_validate(out["scores"])

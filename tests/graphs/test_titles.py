from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.titles import GRAPH, TitleCandidates, generate_title_candidates

STATE = {"title": "原标题", "body": "stub 正文", "brief": "", "style": ""}


async def test_generate_title_candidates_node() -> None:
    out = await generate_title_candidates(STATE, fake_runtime())
    assert isinstance(out["candidates"], TitleCandidates)


async def test_titles_graph() -> None:
    out = await GRAPH.ainvoke(STATE, context=stub_context())
    assert TitleCandidates.model_validate(out["candidates"])

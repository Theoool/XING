from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.researcher import GRAPH, ResearchResult, summarize_research


async def test_summarize_research_node() -> None:
    out = await summarize_research({"brief": "调研"}, fake_runtime())
    assert isinstance(out["result"], ResearchResult)


async def test_researcher_graph() -> None:
    out = await GRAPH.ainvoke({"brief": "调研"}, context=stub_context())
    assert ResearchResult.model_validate(out["result"])

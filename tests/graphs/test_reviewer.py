from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.reviewer import GRAPH, ReviewVerdict, judge_content


async def test_judge_content_node() -> None:
    out = await judge_content({"pack": "审核要点"}, fake_runtime())
    assert isinstance(out["verdict"], ReviewVerdict)


async def test_reviewer_graph() -> None:
    out = await GRAPH.ainvoke({"pack": "审核要点"}, context=stub_context())
    assert ReviewVerdict.model_validate(out["verdict"])

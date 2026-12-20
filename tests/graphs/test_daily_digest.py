from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.daily_digest import GRAPH, DigestDraft, summarize_day


async def test_summarize_day_node() -> None:
    out = await summarize_day({"events": "活动"}, fake_runtime())
    assert isinstance(out["draft"], DigestDraft)


async def test_daily_digest_graph() -> None:
    out = await GRAPH.ainvoke({"events": "活动"}, context=stub_context())
    assert DigestDraft.model_validate(out["draft"])

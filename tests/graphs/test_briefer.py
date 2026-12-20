from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.briefer import GRAPH, BriefDoc, draft_brief

STATE = {
    "goal": "写一篇",
    "content_type": "ARTICLE",
    "instruction": "",
    "context": "材料",
    "evidence": "证据",
}


async def test_draft_brief_node() -> None:
    out = await draft_brief(STATE, fake_runtime())
    assert isinstance(out["brief"], BriefDoc)


async def test_briefer_graph() -> None:
    out = await GRAPH.ainvoke(STATE, context=stub_context())
    assert BriefDoc.model_validate(out["brief"])

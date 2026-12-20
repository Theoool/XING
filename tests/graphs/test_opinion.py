from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.opinion import GRAPH, OpinionVerdicts, judge_opinion

SNAPSHOT = {
    "stances": [
        {
            "index": 1,
            "label": "支持",
            "camp": "SUPPORT",
            "claim": "有理由",
            "audience": "从业者",
            "quote": "原文",
        }
    ],
    "candidates": [
        {
            "index": 1,
            "id": "c1",
            "title": "标题",
            "angle": "角度",
            "audience": "读者",
            "thesis": "论点",
            "stance_indexes": [1],
        }
    ],
    "coverage": {
        "doc_count": 1,
        "source_count": 1,
        "stance_count": 1,
        "camp_counts": {"SUPPORT": 1},
        "missing_camps": [],
        "source_mix": {},
        "ugc_ratio": 0,
    },
}


async def test_judge_opinion_node() -> None:
    out = await judge_opinion({"snapshot": SNAPSHOT}, fake_runtime())
    assert isinstance(out["verdicts"], OpinionVerdicts)


async def test_opinion_graph() -> None:
    out = await GRAPH.ainvoke({"snapshot": SNAPSHOT}, context=stub_context())
    assert OpinionVerdicts.model_validate(out["verdicts"])

from __future__ import annotations

from tests.graphs._b_helpers import (
    FakeExpanderService,
    doc_state,
    stub_context,
)
from xing.graphs.expander import GRAPH
from xing.graphs.expander_helpers import validate_stances
from xing.graphs.expander_types import MAX_ROUNDS
from xing.schemas.expander import StanceItem, StanceSet
from xing.schemas.search_doc import SearchDocState


def test_validate_stances_requires_exact_quote() -> None:
    docs = [SearchDocState.model_validate(doc_state())]
    raw = StanceSet(
        stances=[
            StanceItem(
                doc_index=1,
                label="支持",
                camp="SUPPORT",
                claim="主张",
                audience="人群",
                quote="stub",
            )
        ]
    )
    kept, rejected = validate_stances(raw, docs)
    assert len(kept) == 1 and rejected == 0
    assert kept[0].event_id == "00000000-0000-0000-0000-000000000001"


def test_expander_loop_is_bounded() -> None:
    assert MAX_ROUNDS == 1


async def test_expander_graph_with_fake_service() -> None:
    ctx = stub_context(service=FakeExpanderService())
    out = await GRAPH.ainvoke({"seed_type": "direction", "count": 6}, context=ctx)
    assert out["topic_ids"] == ["topic-1"]
    assert out["stances"][0].quote == "stub"
    assert out["grounded"][0].stance_indexes == [1]

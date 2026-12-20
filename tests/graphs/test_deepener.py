from __future__ import annotations

from tests.graphs._b_helpers import FakeDeepenerService, doc_state, stub_context
from xing.graphs.deepener import GRAPH, fallback_evidence, validate_evidence
from xing.schemas.deepener import DeepenResult, EvidenceItem
from xing.schemas.search_doc import SearchDocState


def test_validate_evidence_requires_quote_substring() -> None:
    docs = [SearchDocState.model_validate(doc_state())]
    digest = DeepenResult(
        thesis="论点",
        differentiator="差异",
        outline=["一", "二", "三"],
        counterpoints=[],
        evidence=[
            EvidenceItem(doc_index=1, role="PRIMARY", quote="stub", claim="判断"),
            EvidenceItem(doc_index=1, role="PRIMARY", quote="不存在", claim="判断"),
        ],
    )
    accepted, rejected = validate_evidence(digest, docs)
    assert len(accepted) == 1 and rejected == 1


def test_fallback_evidence_is_background() -> None:
    docs = [SearchDocState.model_validate(doc_state())]
    evidence = fallback_evidence(docs)
    assert evidence[0].role == "BACKGROUND"
    assert evidence[0].quote


async def test_deepener_graph_with_fake_service() -> None:
    ctx = stub_context(service=FakeDeepenerService())
    out = await GRAPH.ainvoke({"topic_id": "00000000-0000-0000-0000-000000000002"}, context=ctx)
    assert out["evidence"][0].doc_index == 1
    assert out["write_task_id"] == "w"
    assert out["review_task_id"] == "r"

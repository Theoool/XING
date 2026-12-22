"""lead_judge 图：Send 扇出每个事件一次结构化判定（不需要 DB）。"""

from __future__ import annotations

from tests.graphs._b_helpers import fake_runtime, stub_context
from xing.graphs.lead_judge import GRAPH, fan_out, judge_event
from xing.schemas.lead import LeadJudge


async def test_judge_event_returns_judge_payload() -> None:
    out = await judge_event({"event_id": "e1", "prompt": "待判内容"}, fake_runtime())
    assert len(out["judged"]) == 1
    assert out["judged"][0]["event_id"] == "e1"
    assert LeadJudge.model_validate(out["judged"][0]["judge"]) is not None


def test_fan_out_sends_one_branch_per_item() -> None:
    sends = fan_out(
        {"items": [{"event_id": "a", "prompt": "pa"}, {"event_id": "b", "prompt": "pb"}]}
    )
    assert [send.arg["event_id"] for send in sends] == ["a", "b"]
    assert all(send.node == "judge" for send in sends)


async def test_lead_judge_graph_runs_send_fan_out() -> None:
    out = await GRAPH.ainvoke(
        {"items": [{"event_id": "a", "prompt": "pa"}, {"event_id": "b", "prompt": "pb"}]},
        context=stub_context(),
    )
    assert sorted(item["event_id"] for item in out["judged"]) == ["a", "b"]
    for item in out["judged"]:
        assert LeadJudge.model_validate(item["judge"]) is not None

"""选定闸门的纯函数。

这几条断言不值得写得很长，但必须存在：它们是「界面能不能点」和「接口会不会 409」
的唯一共同来源。以前两处各写一遍，漂移的结果是界面放行、接口拒绝 ——
人只会以为系统坏了，而不是以为自己在赌。

不连库：``topic_gate`` 的输入是 ``status`` 与 ``brief``，输出是两个原因码。
纯函数还测不出正确的东西，那多半是它混进了状态。
"""

from __future__ import annotations

from xing.services import topic_gate


def _brief(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "stage": "DEEPENED",
        "thesis": "可撤销性比准确率更影响采用",
        "opinion": {"checked": True, "verdict": "GROUNDED"},
        "stances": [{"label": "A", "camp": "产品", "claim": "x", "audience": "团队"}],
        "evidence_refs": [{"n": 1}, {"n": 2}, {"n": 3}],
    }
    base.update(overrides)
    return base


def test_ready_topic_passes() -> None:
    facts = topic_gate.brief_facts(_brief())
    assert topic_gate.hard_block(status="CANDIDATE", verdict=facts.verdict) is None
    assert topic_gate.soft_gaps(facts) == []
    assert facts.evidence_count == 3
    assert facts.stance_count == 1


def test_reported_status_wins_over_verdict() -> None:
    """已选定的题不该被报成「舆论检测没跑完」—— 那会让人去重跑检测。"""
    assert topic_gate.hard_block(status="SELECTED", verdict="GROUNDED") == "TOPIC_NOT_SELECTABLE"


def test_checked_false_is_not_a_verdict() -> None:
    """``checked=False`` 时即使带着 verdict 也当没有结论。

    这是旧数据里最容易出问题的一处：字段有值 ≠ 检测跑过。
    """
    facts = topic_gate.brief_facts(
        {"opinion": {"checked": False, "verdict": "GROUNDED"}, "thesis": "t"}
    )
    assert facts.verdict is None
    assert topic_gate.hard_block(status="CANDIDATE", verdict=facts.verdict) == "OPINION_PENDING"


def test_failed_opinion_task_reports_failure_not_pending() -> None:
    assert (
        topic_gate.hard_block(status="CANDIDATE", verdict=None, opinion_failed=True)
        == "OPINION_FAILED"
    )


def test_ungrounded_is_denied() -> None:
    assert topic_gate.hard_block(status="CANDIDATE", verdict="UNGROUNDED") == "OPINION_UNGROUNDED"


def test_hotspot_candidate_misses_the_brief_itself() -> None:
    """热点候选只有标题和摘要：缺口应当报「没有简报」，而不是「缺 thesis」。

    只报根因，否则一张空卡片会同时亮三个红点，人反而不知道该先补哪个。
    """
    facts = topic_gate.brief_facts(None)
    assert topic_gate.soft_gaps(facts) == ["brief"]
    missing = topic_gate.missing_items(reason="OPINION_PENDING", gaps=["brief"])
    assert missing == ["opinion", "brief"]


def test_brief_without_thesis_or_evidence_reports_both() -> None:
    facts = topic_gate.brief_facts({"stage": "EXPANDED", "stances": []})
    assert topic_gate.soft_gaps(facts) == ["thesis", "evidence"]


def test_every_code_has_human_text() -> None:
    """原因码没有文案，界面就会把 ``OPINION_PENDING`` 直接显示给人。"""
    for code in topic_gate.BLOCK_DETAIL:
        assert topic_gate.gap_detail(code), code
    for code in topic_gate.GAP_DETAIL:
        assert topic_gate.gap_detail(code), code

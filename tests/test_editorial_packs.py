"""上下文包与门禁的纯函数契约（不碰数据库）。"""

from __future__ import annotations

from xing.editorial.compiler import compile_chat_rules
from xing.editorial.gates import check_grounding
from xing.editorial.packs import ResearchPack, ReviewPack, StanceView


def test_research_pack_carries_stances_gaps_and_mix():
    pack = ResearchPack(
        title="签字权的真空",
        angle="从责任归属切",
        thesis="签字是责任转嫁",
        stances=(
            StanceView(label="某媒体", camp="OPPOSE", claim="这是流程问题"),
            StanceView(label="从业者", camp="EXPERIENCE", claim="签了就要担责"),
        ),
        missing_camps=("CONDITIONAL",),
        source_mix={"MEDIA": 3, "UGC": 1},
    )
    text = pack.render()
    assert "已有立场" in text
    assert "[OPPOSE] 某媒体：这是流程问题" in text
    assert "[EXPERIENCE] 从业者" in text
    assert "缺口" in text and "CONDITIONAL" in text
    assert "MEDIA 3" in text


def test_research_pack_states_absence_instead_of_hiding_it():
    pack = ResearchPack(title="无立场的选题")
    text = pack.render()
    assert "没有采到可用立场" in text


def test_review_pack_carries_thesis_counterpoints_and_gaps():
    pack = ReviewPack(
        title="签字权的真空",
        content_type="ARTICLE",
        body="正文" * 100,
        goal="解释签字为什么失效",
        audience_state="读者听过常见说法",
        thesis="签字是责任转嫁",
        counterpoints=("如果补贴退坡，结论不成立",),
        evidence_gaps=("缺 2026 年数据",),
        facts="[1] PRIMARY《来源》原文：……",
        checks={"anchors": 3, "bandwidth": 0.3},
        focus="检查反例",
    )
    text = pack.render()
    assert "核心论点：签字是责任转嫁" in text
    assert "如果补贴退坡，结论不成立" in text
    assert "缺 2026 年数据" in text
    assert "解释签字为什么失效" in text
    assert "anchors=3" in text


def test_review_pack_says_when_counterpoints_are_missing():
    pack = ReviewPack(title="T", content_type="ARTICLE", body="正文")
    assert "写作时没有记录反例" in pack.render()


def test_grounding_flags_out_of_range_citation():
    report = check_grounding(
        body="这一判断有依据[3]。",
        evidence_count=2,
        evidence_chars=200,
        valid_indices={1, 2},
    )
    assert report.anchor_per_kchar > 0
    assert report.citation_range_ok is False
    assert report.out_of_range == (3,)


def test_grounding_degrades_without_evidence_or_anchors():
    empty = check_grounding(body="正文" * 50, evidence_count=0, evidence_chars=0)
    assert empty.degraded is True
    ignored = check_grounding(body="正文" * 50, evidence_count=1, evidence_chars=100)
    assert ignored.anchors == 0
    assert ignored.degraded is True
    cited = check_grounding(body="正文" * 50 + "[1]", evidence_count=1, evidence_chars=100)
    assert cited.degraded is False


def test_chat_rules_change_with_intent():
    status = compile_chat_rules("STATUS")
    chitchat = compile_chat_rules("CHITCHAT")
    unknown = compile_chat_rules("")
    assert "system_state" in status
    assert "不需要调用工具" in chitchat
    assert "系统" not in unknown or "本类请求" not in unknown
    assert status != chitchat

"""语料级 AI 腔体检（纯函数）。"""

from __future__ import annotations

import json

from xing.style.quality import compare_reports, corpus_report

AI_ISH = (
    "首先，我们需要认识到内容行业的深刻变革。其次，这不仅仅是一次技术升级，"
    "更是一次认知重构。换言之，真正的竞争优势在于持续学习。"
    "综上所述，在这个时代，每个人都值得深思。"
)

HUMAN_ISH = (
    "上周我把三个选题全毙了。\n\n"
    "不是没东西写，是写了也没人想看。读者不缺信息，缺的是判断。\n\n"
    "所以我现在只问一句：这句话，只有我能说吗？"
)


def test_empty_corpus_returns_zeroes() -> None:
    report = corpus_report([])
    assert report["count"] == 0
    assert report["shape"]["pairs"] == 0


def test_corpus_report_is_json_serializable_and_measures_slop() -> None:
    report = corpus_report([AI_ISH, HUMAN_ISH])
    json.dumps(report)
    assert report["count"] == 2
    assert 0.0 <= report["slop"]["medium_or_high_share"] <= 1.0
    assert report["slop"]["mean"] > 0
    assert report["shape"]["pairs"] == 1
    patterns = {item["pattern"] for item in report["top_hits"]}
    assert any("首先" in pattern or "综上" in pattern or "不是" in pattern for pattern in patterns)


def test_single_doc_has_no_pairwise_shape() -> None:
    report = corpus_report([HUMAN_ISH])
    assert report["count"] == 1
    assert report["shape"]["pairs"] == 0
    assert report["shape"]["mean_similarity"] == 0.0


def test_compare_reports_verdict_improved() -> None:
    before = {
        "count": 10,
        "slop": {"mean": 20.0, "medium_or_high_share": 0.6},
        "shape": {"mean_similarity": 0.5},
    }
    after = {
        "count": 10,
        "slop": {"mean": 12.0, "medium_or_high_share": 0.3},
        "shape": {"mean_similarity": 0.4},
    }
    result = compare_reports(before, after)
    assert result["verdict"] == "IMPROVED"
    assert set(result["improved"]) == {
        "slop_mean",
        "slop_medium_or_high_share",
        "shape_mean_similarity",
    }
    assert result["regressed"] == []
    assert result["deltas"]["slop_mean"]["delta"] == -8.0


def test_compare_reports_mixed_and_unchanged() -> None:
    base = {
        "count": 5,
        "slop": {"mean": 10.0, "medium_or_high_share": 0.4},
        "shape": {"mean_similarity": 0.4},
    }
    mixed = compare_reports(
        base,
        {
            "count": 5,
            "slop": {"mean": 8.0, "medium_or_high_share": 0.5},
            "shape": {"mean_similarity": 0.4},
        },
    )
    assert mixed["verdict"] == "MIXED"
    assert mixed["improved"] == ["slop_mean"]
    assert mixed["regressed"] == ["slop_medium_or_high_share"]
    assert compare_reports(base, base)["verdict"] == "UNCHANGED"

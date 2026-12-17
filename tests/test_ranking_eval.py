"""推荐评测口径与反馈先验纯函数测试。"""

from __future__ import annotations

from xing.services.feedback_prior import (
    MAX_FACTOR,
    MIN_FACTOR,
    build_prior,
)
from xing.services.ranking_eval import (
    evaluate_ranking,
    funnel_rates,
    grade_for_status,
    mrr,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
)


def test_grade_for_status_distinguishes_actions_and_unlabeled() -> None:
    assert grade_for_status("TOPIC") == 3.0
    assert grade_for_status("RESEARCHING") == 2.0
    assert grade_for_status("SAVED") == 1.0
    assert grade_for_status("IGNORED") == 0.0
    assert grade_for_status("NEW") is None
    assert grade_for_status(None) is None


def test_precision_recall_mrr_basic() -> None:
    ranked = ["a", "b", "c", "d"]
    relevant = {"b", "d"}
    assert precision_at_k(ranked, relevant, 2) == 0.5
    assert recall_at_k(ranked, relevant, 2) == 0.5
    assert mrr(ranked, relevant) == 0.5
    assert precision_at_k(ranked, relevant, 4) == 0.5
    assert recall_at_k(ranked, relevant, 4) == 1.0
    assert mrr(["x", "y"], relevant) == 0.0


def test_short_list_does_not_dilute_precision() -> None:
    # 实际只返回 1 条时，precision@5 不应该按 5 做分母
    assert precision_at_k(["a"], {"a"}, 5) == 1.0


def test_metrics_return_none_without_signal() -> None:
    assert precision_at_k([], {"a"}, 5) is None
    assert recall_at_k(["a"], set(), 5) is None
    assert mrr(["a"], set()) is None
    assert ndcg_at_k(["a"], {}, 5) is None
    assert ndcg_at_k(["a"], {"a": 0.0}, 5) is None


def test_ndcg_rewards_putting_relevant_items_first() -> None:
    relevance = {"a": 3.0, "b": 1.0, "c": 0.0}
    assert ndcg_at_k(["a", "b", "c"], relevance, 3) == 1.0
    ordered = ndcg_at_k(["a", "b", "c"], relevance, 3)
    reversed_order = ndcg_at_k(["c", "b", "a"], relevance, 3)
    assert 0.0 < reversed_order < ordered


def test_evaluate_ranking_reports_all_cutoffs() -> None:
    report = evaluate_ranking(
        ["a", "b", "c"],
        {"a": 3.0, "b": 0.0, "d": 2.0},
        k_values=(2, 3),
    )
    assert report["ranked"] == 3
    assert report["labeled"] == 3
    assert report["relevant"] == 2
    for key in ("precision@2", "recall@2", "ndcg@2", "precision@3", "recall@3", "ndcg@3"):
        assert key in report
    assert report["mrr"] == 1.0


def test_funnel_rates_excludes_pending_from_decision_denominator() -> None:
    rates = funnel_rates(
        {"TOPIC": 2, "RESEARCHING": 1, "SAVED": 1, "IGNORED": 2, "NEW": 4}
    )
    assert rates["total"] == 10
    assert rates["adopted"] == 4
    assert rates["decided"] == 6
    assert rates["adoption_rate"] == round(4 / 6, 4)
    assert rates["ignore_rate"] == round(2 / 6, 4)
    assert rates["pending_rate"] == 0.4


def test_funnel_rates_empty_has_no_rates() -> None:
    rates = funnel_rates({})
    assert rates["total"] == 0
    assert rates["adoption_rate"] is None
    assert rates["ignore_rate"] is None
    assert rates["pending_rate"] is None


def test_prior_is_neutral_without_feedback_or_balanced_feedback() -> None:
    prior = build_prior({})
    assert prior.factor("p1") == 1.0
    assert prior.factor(None) == 1.0
    assert prior.reason("p1") is None
    balanced = build_prior({"p1": {"TOPIC": 4, "IGNORED": 4}})
    assert balanced.factor("p1") == 1.0
    assert balanced.reason("p1", "AI 与工作") == "栏目「AI 与工作」历史采纳 4/8"


def test_prior_is_bounded_and_direction_follows_adoption() -> None:
    prior = build_prior(
        {
            "liked": {"TOPIC": 20, "RESEARCHING": 2, "IGNORED": 0},
            "ignored": {"TOPIC": 0, "IGNORED": 20},
            "tiny": {"SAVED": 1, "IGNORED": 0},
        }
    )
    assert 1.0 < prior.factor("liked") <= MAX_FACTOR
    assert MIN_FACTOR <= prior.factor("ignored") < 1.0
    # 只采纳过 1 条时平滑项占主导，只轻微上浮
    assert 1.0 < prior.factor("tiny") < 1.05
    assert prior.factor("unknown") == 1.0
    assert prior.reason("unknown") is None

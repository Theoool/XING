"""爆款判定（xing.viral.scoring）与角度整理（xing.viral.angles）的纯函数契约。"""

from __future__ import annotations

from xing.viral.angles import normalize_angles, pick_angle
from xing.viral.scoring import content_signals, score_viral


def test_missing_metrics_are_unscored_not_zero():
    result = score_viral({})
    assert result.score == 0.0
    assert result.tier == "UNSCORED"
    assert result.confidence == "NONE"
    assert result.breakdown["engagement"] is None
    assert result.breakdown["missing"] == ["engagement"]


def test_more_engagement_scores_higher():
    small = score_viral(
        {"likes": 50, "comments": 5, "shares": 2, "saves": 10, "age_hours": 24, "followers": 10000}
    )
    big = score_viral(
        {
            "likes": 50000,
            "comments": 5000,
            "shares": 2000,
            "saves": 10000,
            "age_hours": 24,
            "followers": 10000,
        }
    )
    assert big.score > small.score
    assert big.tier in {"A", "S"}
    assert small.tier in {"B", "C"}


def test_velocity_and_anomaly_raise_score():
    baseline = score_viral({"likes": 1000, "age_hours": 24})
    fast = score_viral({"likes": 1000, "age_hours": 2})
    assert fast.score > baseline.score
    assert fast.breakdown["velocity_score"] > baseline.breakdown["velocity_score"]

    large_account = score_viral({"likes": 1000, "followers": 100000})
    small_account = score_viral({"likes": 1000, "followers": 1000})
    assert small_account.score > large_account.score
    # engagement / followers = 1 → 100 * 1 / 5 = 20
    assert small_account.breakdown["anomaly_score"] == 20.0
    assert small_account.confidence == "MEDIUM"


def test_views_only_is_converted_and_marked():
    result = score_viral({"views": 100000})
    assert result.breakdown["engagement_source"] == "views_x_0.02"
    assert result.breakdown["engagement"] == 2000.0
    assert result.tier == "B"
    assert result.confidence == "LOW"


def test_confidence_needs_all_three_components_for_high():
    low = score_viral({"likes": 100})
    medium = score_viral({"likes": 100, "age_hours": 5})
    high = score_viral({"likes": 100, "age_hours": 5, "followers": 500})
    assert low.confidence == "LOW"
    assert medium.confidence == "MEDIUM"
    assert high.confidence == "HIGH"


def test_score_is_clamped_to_zero_hundred():
    giant = score_viral(
        {
            "likes": 10**12,
            "comments": 10**12,
            "shares": 10**12,
            "saves": 10**12,
            "age_hours": 0.1,
            "followers": 1,
        }
    )
    assert 0.0 <= giant.score <= 100.0
    assert giant.tier == "S"

    garbage = score_viral({"likes": -5, "comments": "NaN", "age_hours": 0})
    assert garbage.tier == "UNSCORED"


def test_content_signals_are_deterministic():
    signals = content_signals("3 个方法，你中了吗？", "第一段😀\n\n第二段？\n第二段续")
    assert signals["title_chars"] == 11
    assert signals["title_has_number"] is True
    assert signals["title_has_question"] is True
    assert signals["paragraph_count"] == 3
    assert signals["question_count"] == 1
    assert signals["has_emoji"] is True


def test_normalize_angles_repairs_ids_and_recommendation():
    raw = [
        {"id": "dup", "title": "A", "score": 80, "recommended": True},
        {"id": "dup", "title": "B", "score": 70, "recommended": False},
        {"title": "C", "score": 60, "recommended": False},
    ]
    angles, chosen = normalize_angles(raw, "dup")
    ids = [item["id"] for item in angles]
    assert len(set(ids)) == 3
    assert ids[0] == "dup"
    assert chosen == "dup"
    assert [item["recommended"] for item in angles] == [True, False, False]

    # 推荐 id 落空 → 回退到 recommended=True；再落空 → 回退到最高分
    angles2, chosen2 = normalize_angles(raw, "missing")
    assert chosen2 == "dup"
    no_flag = [dict(item, recommended=False) for item in raw]
    no_flag[2]["score"] = 99
    _angles3, chosen3 = normalize_angles(no_flag, "missing")
    assert chosen3 == "a3"
    assert pick_angle(angles, "dup")["title"] == "A"
    assert pick_angle(angles, None)["title"] == "A"
    assert pick_angle(angles, "nope") is None

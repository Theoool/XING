"""GEPA 离线种子的纯函数契约。"""

from __future__ import annotations

from xing.style import gepa


def _fingerprint() -> dict:
    return {
        "sentence": {"mean": 22.0},
        "person": {"first": 0.3, "second": 0.1},
        "rhetoric": {"absolute": 0.01},
    }


def test_signal_weights_ignore_unknown_signals() -> None:
    weights = gepa.signal_weights(
        [
            {"signal": "add_first_person", "confidence": 0.8},
            {"signal": "add_first_person", "confidence": 0.6},
            {"signal": "not_a_rule", "confidence": 1.0},
        ]
    )
    assert weights == {"add_first_person": 1.4}


def test_mine_builds_single_and_pair_candidates() -> None:
    candidates = gepa.mine({"add_first_person": 2.0, "soften": 1.0})
    keys = {candidate.key for candidate in candidates}
    assert "add_first_person" in keys
    assert "soften" in keys
    assert "add_first_person|soften" in keys


def test_score_flags_conflict_against_fingerprint() -> None:
    weights = {"add_first_person": 1.0}
    candidate = gepa.Candidate(
        signals=("add_first_person",),
        rules=(gepa.SIGNAL_RULES["add_first_person"],),
    )
    low_first = {"person": {"first": 0.0}, "sentence": {}, "rhetoric": {}}
    result = gepa.score(candidate, weights, low_first)
    assert result["conflict"] == 1.0
    assert result["score"] < 0.5


def test_pareto_drops_dominated_candidate() -> None:
    scored = [
        {
            "signals": ["a"],
            "rules": ["a"],
            "coverage": 1.0,
            "conflict": 0.0,
            "compactness": 0.9,
            "score": 0.9,
        },
        {
            "signals": ["b"],
            "rules": ["b"],
            "coverage": 0.5,
            "conflict": 0.0,
            "compactness": 0.9,
            "score": 0.5,
        },
    ]
    front = gepa.pareto(scored)
    assert [item["signals"] for item in front] == [["a"]]

"""AI 质量发布门禁：离线契约通过，坏报告被拒绝。"""

from __future__ import annotations

import json
from pathlib import Path

from xing.core.eval_gate import check_report, check_scoring_contract, offline_gate

ROOT = Path(__file__).resolve().parents[1]


def test_repository_offline_quality_gate_passes() -> None:
    assert offline_gate(ROOT) == []


def test_scoring_contract_is_deterministic() -> None:
    assert check_scoring_contract() == []


def _write_report(path: Path, summaries: list[dict]) -> Path:
    path.write_text(
        json.dumps({"count": len(summaries), "summaries": summaries}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def _good_summary(slug: str) -> dict:
    return {
        "slug": slug,
        "status": "PASSED",
        "must_cite_ok": True,
        "search_degraded": False,
        "grounding_degraded": False,
        "unsupported_ratio": 0.1,
    }


def test_report_gate_accepts_results_above_thresholds(tmp_path: Path) -> None:
    summaries = [_good_summary(f"topic-{index}") for index in range(23)]
    report = _write_report(tmp_path / "index.json", summaries)
    assert check_report(report, ROOT) == []


def test_report_gate_rejects_errors_degradation_and_weak_results(tmp_path: Path) -> None:
    summaries = [_good_summary(f"topic-{index}") for index in range(7)]
    summaries.append({"slug": "failed", "error": "model timeout"})
    for index in range(4):
        summaries.append(
            {
                **_good_summary(f"degraded-{index}"),
                "status": "WAITING_HUMAN",
                "must_cite_ok": False,
                "search_degraded": True,
                "grounding_degraded": True,
                "unsupported_ratio": 0.8,
            }
        )
    report = _write_report(tmp_path / "index.json", summaries)
    issues = check_report(report, ROOT)
    assert any("错误率" in issue for issue in issues)
    assert any("通过率" in issue for issue in issues)
    assert any("引用完整率" in issue for issue in issues)
    assert any("检索降级率" in issue for issue in issues)
    assert any("无支撑段落" in issue for issue in issues)


def test_report_gate_accepts_review_pass_waiting_human(tmp_path: Path) -> None:
    """评审 PASS 后停人工终审（WAITING_HUMAN）算通过，不能被当成 0 通过率。"""
    summaries = [
        {**_good_summary(f"topic-{index}"), "status": "WAITING_HUMAN", "verdict": "PASS"}
        for index in range(23)
    ]
    report = _write_report(tmp_path / "index.json", summaries)
    assert check_report(report, ROOT) == []


def test_report_gate_rejects_waiting_human_without_pass_verdict(tmp_path: Path) -> None:
    summaries = [
        {**_good_summary(f"topic-{index}"), "status": "WAITING_HUMAN", "verdict": "FAIL"}
        for index in range(23)
    ]
    report = _write_report(tmp_path / "index.json", summaries)
    issues = check_report(report, ROOT)
    assert any("通过率" in issue for issue in issues)

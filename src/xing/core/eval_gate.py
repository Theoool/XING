"""AI 质量发布门禁。

两种检查严格分开：

* **离线门禁**（CI 默认）：校验金标集、评分口径、报告阈值配置与指标纯函数，
  不调用模型、不连数据库，零费用且可重复。
* **线上报告门禁**：读取真实 ``eval_run.py`` 产物，按 ``evals/gate.json``
  检查通过率、引用完整率、降级率和无支撑段落占比，不达标直接失败。

真实跑分仍由 ``scripts/eval/eval_gate.py --run-live`` 显式触发；默认离线模式
不会暗中花钱。
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from xing.evals.datasets import validate_catalog
from xing.evals.metrics import check_experiment_payload, summarize_calls
from xing.services.ranking_eval import evaluate_ranking

DIMENSIONS = (
    "论点清晰度",
    "证据充分性",
    "反方处理",
    "结构",
    "可读性",
    "事实准确",
    "原创性",
    "平台适配",
)
_ALLOWED_CONTENT_TYPES = {"ARTICLE", "POST", "VIDEO_SCRIPT", "AUDIO", "OTHER"}


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("顶层必须是 JSON 对象")
    return value


def check_config(root: Path) -> list[str]:
    issues: list[str] = []
    path = root / "evals" / "gate.json"
    if not path.exists():
        return [f"{path}: 缺少发布门禁配置"]
    try:
        cfg = _load_json(path)
    except (OSError, ValueError) as exc:
        return [f"{path}: 无法解析（{exc}）"]
    if not isinstance(cfg.get("golden_count_min"), int) or cfg["golden_count_min"] < 1:
        issues.append("gate.json: golden_count_min 必须是正整数")
    live = cfg.get("live")
    if not isinstance(live, dict):
        issues.append("gate.json: live 必须是对象")
        return issues
    for key in (
        "min_pass_rate",
        "min_cite_ok_rate",
        "max_error_rate",
        "max_search_degraded_rate",
        "max_grounding_degraded_rate",
        "max_mean_unsupported_ratio",
    ):
        value = live.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            issues.append(f"gate.json: live.{key} 必须是数字")
        elif not 0.0 <= float(value) <= 1.0:
            issues.append(f"gate.json: live.{key} 必须在 0~1 之间")
    langgraph = cfg.get("langgraph")
    if not isinstance(langgraph, dict):
        issues.append("gate.json: langgraph 必须是对象")
    else:
        for key in (
            "max_invalid_output_rate",
            "max_schema_fallback_rate",
            "min_pass_rate",
        ):
            value = langgraph.get(key)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                issues.append(f"gate.json: langgraph.{key} 必须是数字")
            elif not 0.0 <= float(value) <= 1.0:
                issues.append(f"gate.json: langgraph.{key} 必须在 0~1 之间")
    return issues


def check_golden(root: Path) -> list[str]:
    issues: list[str] = []
    golden = root / "evals" / "golden"
    if not golden.is_dir():
        return [f"{golden}: 金标目录不存在"]
    dirs = sorted(path for path in golden.iterdir() if path.is_dir())
    cfg = _load_json(root / "evals" / "gate.json")
    minimum = int(cfg.get("golden_count_min") or 1)
    if len(dirs) < minimum:
        issues.append(f"金标数量 {len(dirs)} 小于门禁要求 {minimum}")

    seen_slugs: set[str] = set()
    for folder in dirs:
        try:
            topic = _load_json(folder / "topic.json")
            expected = _load_json(folder / "expected.json")
        except (OSError, ValueError) as exc:
            issues.append(f"{folder.name}: 无法读取金标（{exc}）")
            continue
        slug = topic.get("slug")
        if slug != folder.name:
            issues.append(f"{folder.name}: slug 与目录名不一致")
        if not isinstance(slug, str) or slug in seen_slugs:
            issues.append(f"{folder.name}: slug 缺失或重复")
        else:
            seen_slugs.add(slug)
        for key in ("slug", "title", "angle", "content_type", "audience", "source_hint"):
            value = topic.get(key)
            if not isinstance(value, str) or not value.strip():
                issues.append(f"{folder.name}/topic.json: {key} 缺失")
        if topic.get("content_type") not in _ALLOWED_CONTENT_TYPES:
            issues.append(f"{folder.name}/topic.json: content_type 非法")
        must_cover = topic.get("must_cover")
        if not isinstance(must_cover, list) or len(must_cover) < 3:
            issues.append(f"{folder.name}/topic.json: must_cover 至少 3 项")

        answers = expected.get("must_answer")
        forbidden = expected.get("forbidden_claims")
        if not isinstance(answers, list) or len(answers) < 2:
            issues.append(f"{folder.name}/expected.json: must_answer 至少 2 项")
        if not isinstance(forbidden, list) or not forbidden:
            issues.append(f"{folder.name}/expected.json: forbidden_claims 不能为空")
        cite_min = expected.get("must_cite_min")
        if not isinstance(cite_min, int) or not 1 <= cite_min <= 10:
            issues.append(f"{folder.name}/expected.json: must_cite_min 必须在 1~10")
        max_chars = expected.get("max_chars")
        if not isinstance(max_chars, int) or not 1400 <= max_chars <= 3000:
            issues.append(f"{folder.name}/expected.json: max_chars 必须在 1400~3000")
    return issues


def check_rubric(root: Path) -> list[str]:
    issues: list[str] = []
    rubric = root / "evals" / "rubrics" / "editorial.md"
    if not rubric.exists():
        return [f"{rubric}: 缺少编辑评分 Rubric"]
    text = rubric.read_text(encoding="utf-8")
    for dimension in DIMENSIONS:
        if dimension not in text:
            issues.append(f"editorial.md: 缺少评分维度「{dimension}」")
    scores = root / "evals" / "rubrics" / "scores.csv"
    if not scores.exists():
        issues.append(f"{scores}: 缺少人工评分模板")
    else:
        with scores.open(encoding="utf-8", newline="") as handle:
            header = next(csv.reader(handle), [])
        expected = ["run_ts", "slug", *DIMENSIONS, "备注"]
        if header != expected:
            issues.append(f"scores.csv: 表头应为 {expected}")
    return issues


def check_scoring_contract() -> list[str]:
    """用固定小手算例守住排序指标口径，防止公式重构静默漂移。"""
    report = evaluate_ranking(
        ["a", "b", "c"],
        {"a": 3.0, "b": 1.0, "c": 0.0},
        k_values=(2, 3),
    )
    expected = {
        "precision@2": 1.0,
        "recall@2": 1.0,
        "ndcg@3": 1.0,
        "mrr": 1.0,
    }
    issues: list[str] = []
    for key, want in expected.items():
        got = report.get(key)
        if not isinstance(got, (int, float)) or abs(float(got) - want) > 1e-6:
            issues.append(f"ranking_eval: {key} 期望 {want}，实际 {got}")
    worse = evaluate_ranking(["c", "a"], {"a": 3.0, "c": 0.0}, k_values=(1,))
    if not isinstance(worse.get("precision@1"), (int, float)) or worse["precision@1"] != 0.0:
        issues.append("ranking_eval: 无关项排首位时 precision@1 应为 0")
    return issues


def check_report(report_path: Path, root: Path) -> list[str]:
    issues: list[str] = []
    if not report_path.exists():
        return [f"{report_path}: 评测报告不存在"]
    try:
        payload = _load_json(report_path)
    except (OSError, ValueError) as exc:
        return [f"{report_path}: 无法解析评测报告（{exc}）"]
    cfg = _load_json(root / "evals" / "gate.json")
    raw_live = cfg.get("live")
    live: dict[str, Any] = raw_live if isinstance(raw_live, dict) else {}
    summaries = payload.get("summaries")
    if not isinstance(summaries, list) or not summaries:
        return [f"{report_path}: summaries 为空，不能作为发布依据"]

    minimum = int(cfg.get("golden_count_min") or 1)
    if len(summaries) < minimum:
        issues.append(f"报告只有 {len(summaries)} 条，小于最低样本数 {minimum}")
    errors = [item for item in summaries if isinstance(item, dict) and item.get("error")]
    ok = [item for item in summaries if isinstance(item, dict) and not item.get("error")]
    total = len(summaries)
    error_rate = len(errors) / total
    if error_rate > float(live.get("max_error_rate", 0.0)):
        issues.append(f"错误率 {error_rate:.3f} 超过阈值 {live.get('max_error_rate')}")

    def rate(items: list[dict[str, Any]], predicate) -> float:
        return sum(1 for item in items if predicate(item)) / len(items) if items else 0.0

    def _passed(item: dict[str, Any]) -> bool:
        """通过 = 机器评审放行。终态 PASSED，或评审 PASS 后停在人工终审（WAITING_HUMAN）。"""
        return item.get("status") == "PASSED" or str(item.get("verdict") or "").upper() == "PASS"

    pass_rate = rate(ok, _passed)
    if pass_rate < float(live.get("min_pass_rate", 0.0)):
        issues.append(f"通过率 {pass_rate:.3f} 低于阈值 {live.get('min_pass_rate')}")
    cite_rate = rate(ok, lambda item: item.get("must_cite_ok") is True)
    if cite_rate < float(live.get("min_cite_ok_rate", 0.0)):
        issues.append(f"引用完整率 {cite_rate:.3f} 低于阈值 {live.get('min_cite_ok_rate')}")
    search_degraded = rate(ok, lambda item: item.get("search_degraded") is True)
    if search_degraded > float(live.get("max_search_degraded_rate", 1.0)):
        issues.append(
            f"检索降级率 {search_degraded:.3f} 超过阈值 {live.get('max_search_degraded_rate')}"
        )
    grounding_degraded = rate(ok, lambda item: item.get("grounding_degraded") is True)
    if grounding_degraded > float(live.get("max_grounding_degraded_rate", 1.0)):
        issues.append(
            f"归因降级率 {grounding_degraded:.3f} 超过阈值 "
            f"{live.get('max_grounding_degraded_rate')}"
        )
    values = [
        float(item["unsupported_ratio"])
        for item in ok
        if isinstance(item.get("unsupported_ratio"), (int, float))
    ]
    mean_unsupported = sum(values) / len(values) if values else 0.0
    if mean_unsupported > float(live.get("max_mean_unsupported_ratio", 1.0)):
        issues.append(
            f"平均无支撑段落占比 {mean_unsupported:.3f} 超过阈值 "
            f"{live.get('max_mean_unsupported_ratio')}"
        )
    return issues


def check_metrics_contract() -> list[str]:
    """用合成账本行校验指标口径，避免看板/门禁公式漂移。"""
    rows = [
        {"status": "SUCCEEDED", "output_mode": "json_schema", "latency_ms": 100, "cost": 0.01},
        {"status": "SUCCEEDED", "output_mode": "function_calling", "latency_ms": 300, "cost": 0.02},
        {
            "status": "FAILED",
            "output_mode": "json_schema",
            "latency_ms": 200,
            "error": {"code": "INVALID_OUTPUT"},
        },
    ]
    report = summarize_calls(rows)
    issues: list[str] = []
    if report["invalid_output_rate"] != 0.333333:
        issues.append("metrics: invalid_output_rate 口径错误")
    if report["schema_fallback_rate"] != 0.5:
        issues.append("metrics: schema_fallback_rate 口径错误")
    if report["p95_latency_ms"] != 290.0:
        issues.append(f"metrics: p95_latency_ms 口径错误（{report['p95_latency_ms']}）")
    return issues


def check_experiment_report(report_path: Path, root: Path) -> list[str]:
    if not report_path.exists():
        return [f"{report_path}: experiment 报告不存在"]
    try:
        payload = _load_json(report_path)
    except (OSError, ValueError) as exc:
        return [f"{report_path}: 无法解析 experiment 报告（{exc}）"]
    cfg = _load_json(root / "evals" / "gate.json")
    thresholds = cfg.get("langgraph")
    if not isinstance(thresholds, dict):
        return ["gate.json: 缺少 langgraph 阈值"]
    return check_experiment_payload(payload, thresholds)


def offline_gate(root: Path) -> list[str]:
    issues: list[str] = []
    issues.extend(check_config(root))
    if not (root / "evals" / "gate.json").exists():
        return issues
    issues.extend(check_golden(root))
    issues.extend(check_rubric(root))
    issues.extend(check_scoring_contract())
    issues.extend(validate_catalog(root))
    issues.extend(check_metrics_contract())
    return issues


__all__ = [
    "DIMENSIONS",
    "check_config",
    "check_experiment_report",
    "check_golden",
    "check_metrics_contract",
    "check_report",
    "check_rubric",
    "check_scoring_contract",
    "offline_gate",
]

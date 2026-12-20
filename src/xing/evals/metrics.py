"""LangGraph experiment metrics and thresholds (F3).

纯函数：输入是 ``llm_calls`` / experiment rows 的序列化字典，输出是稳定的
聚合指标。CI 可以直接用合成样本校验口径，不连接数据库、不调用模型。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any


def _float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    return default


def _int(value: object, default: int = 0) -> int:
    return int(_float(value, float(default)))


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    position = (len(ordered) - 1) * max(0.0, min(1.0, p))
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    fraction = position - low
    return round(ordered[low] + (ordered[high] - ordered[low]) * fraction, 3)


def _error_code(row: Mapping[str, Any]) -> str:
    error = row.get("error")
    if isinstance(error, Mapping):
        return str(error.get("code") or "")
    return str(row.get("error_code") or "")


def summarize_calls(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarize llm_calls rows into cost/latency/invalid/fallback metrics."""
    items = list(rows)
    succeeded = [item for item in items if str(item.get("status") or "").upper() == "SUCCEEDED"]
    failures = [item for item in items if str(item.get("status") or "").upper() == "FAILED"]
    invalid = [item for item in failures if _error_code(item) == "INVALID_OUTPUT"]
    schema_rows = [item for item in succeeded if item.get("output_mode")]
    fallback = [item for item in schema_rows if str(item.get("output_mode")) != "json_schema"]
    latencies = [
        _float(item.get("latency_ms")) for item in items if item.get("latency_ms") is not None
    ]
    total_cost = sum(_float(item.get("cost")) for item in items)
    input_tokens = sum(_int(item.get("input_tokens")) for item in items)
    output_tokens = sum(_int(item.get("output_tokens")) for item in items)
    return {
        "calls": len(items),
        "succeeded": len(succeeded),
        "failed": len(failures),
        "invalid_output_rate": round(len(invalid) / len(items), 6) if items else 0.0,
        "schema_calls": len(schema_rows),
        "schema_fallback_rate": round(len(fallback) / len(schema_rows), 6) if schema_rows else 0.0,
        "total_cost": round(total_cost, 8),
        "avg_cost": round(total_cost / len(items), 8) if items else 0.0,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "p50_latency_ms": percentile(latencies, 0.50),
        "p95_latency_ms": percentile(latencies, 0.95),
    }


def summarize_results(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarize evaluation cases grouped by agent."""
    items = list(rows)
    by_agent: dict[str, list[Mapping[str, Any]]] = {}
    for item in items:
        agent = str(item.get("agent") or "unknown")
        by_agent.setdefault(agent, []).append(item)

    def _group(group: list[Mapping[str, Any]]) -> dict[str, Any]:
        passed = sum(1 for item in group if bool(item.get("passed", item.get("ok", False))))
        calls = [
            item for item in group if item.get("output_mode") is not None or item.get("status")
        ]
        metrics = summarize_calls(calls) if calls else {}
        return {
            "cases": len(group),
            "passed": passed,
            "pass_rate": round(passed / len(group), 6) if group else 0.0,
            "invalid_output_rate": metrics.get("invalid_output_rate", 0.0),
            "schema_fallback_rate": metrics.get("schema_fallback_rate", 0.0),
            "avg_cost": metrics.get("avg_cost", 0.0),
            "p95_latency_ms": metrics.get("p95_latency_ms"),
        }

    groups = {agent: _group(group) for agent, group in sorted(by_agent.items())}
    overall_cases = len(items)
    overall_passed = sum(1 for item in items if bool(item.get("passed", item.get("ok", False))))
    call_rows = [
        item for item in items if item.get("output_mode") is not None or item.get("status")
    ]
    call_metrics = summarize_calls(call_rows) if call_rows else {}
    return {
        "cases": overall_cases,
        "pass_rate": round(overall_passed / overall_cases, 6) if overall_cases else 0.0,
        "invalid_output_rate": call_metrics.get("invalid_output_rate", 0.0),
        "schema_fallback_rate": call_metrics.get("schema_fallback_rate", 0.0),
        "avg_cost": call_metrics.get("avg_cost", 0.0),
        "p95_latency_ms": call_metrics.get("p95_latency_ms"),
        "by_agent": groups,
    }


def build_experiment_report(
    *,
    agent: str,
    prompt_version: str,
    dataset: str,
    rows: Iterable[Mapping[str, Any]],
    received_at: datetime | None = None,
) -> dict[str, Any]:
    now = received_at or datetime.now(UTC)
    items = list(rows)
    return {
        "experiment": f"{agent}-{prompt_version}-{now.strftime('%Y-%m-%d')}",
        "agent": agent,
        "prompt_version": prompt_version,
        "dataset": dataset,
        "received_at": now.isoformat(),
        "results": items,
        "metrics": summarize_results(items),
    }


def check_experiment_payload(
    payload: Mapping[str, Any], thresholds: Mapping[str, Any]
) -> list[str]:
    """Apply the LangGraph quality thresholds to an experiment report."""
    issues: list[str] = []
    metrics = payload.get("metrics")
    if not isinstance(metrics, Mapping):
        results = payload.get("results")
        metrics = summarize_results(results if isinstance(results, list) else [])
    max_invalid = _float(thresholds.get("max_invalid_output_rate"), 0.02)
    max_fallback = _float(thresholds.get("max_schema_fallback_rate"), 0.05)
    min_pass = _float(thresholds.get("min_pass_rate"), 0.8)
    invalid = _float(metrics.get("invalid_output_rate"))
    fallback = _float(metrics.get("schema_fallback_rate"))
    pass_rate = _float(metrics.get("pass_rate"))
    if invalid > max_invalid:
        issues.append(f"invalid_output_rate {invalid:.3f} > {max_invalid:.3f}")
    if fallback > max_fallback:
        issues.append(f"schema_fallback_rate {fallback:.3f} > {max_fallback:.3f}")
    if pass_rate < min_pass:
        issues.append(f"pass_rate {pass_rate:.3f} < {min_pass:.3f}")
    by_agent = metrics.get("by_agent")
    if isinstance(by_agent, Mapping):
        for agent, item in by_agent.items():
            if isinstance(item, Mapping) and _float(item.get("pass_rate")) < min_pass:
                issues.append(
                    f"{agent} pass_rate {_float(item.get('pass_rate')):.3f} < {min_pass:.3f}"
                )
    return issues


__all__ = [
    "build_experiment_report",
    "check_experiment_payload",
    "percentile",
    "summarize_calls",
    "summarize_results",
]

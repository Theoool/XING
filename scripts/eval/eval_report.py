"""汇总 eval_run 的产出：一次看基线，两次看 A/B。

用法：

    python scripts/eval/eval_report.py evals/.runs/20261210T120000Z
    python scripts/eval/eval_report.py <before> <after>

只读 JSON，不连数据库，不改任何文件（除 --out 指定的输出）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

KEY_METRICS = (
    ("anchors", "锚点数"),
    ("bandwidth", "证据带宽"),
    ("unsupported_ratio", "无支撑段落占比"),
    ("chars", "正文字数"),
    ("evidence_refs", "证据条数"),
    ("claims", "claims"),
    ("spans", "spans"),
    ("attempt", "修订轮次"),
    ("cost", "成本"),
)


def load_index(path: Path) -> dict[str, Any]:
    target = path / "index.json" if path.is_dir() else path
    return json.loads(target.read_text(encoding="utf-8"))


def _numbers(summaries: list[dict], key: str) -> list[float]:
    values: list[float] = []
    for item in summaries:
        value = item.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            values.append(float(value))
    return values


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return round(ordered[middle], 3)
    return round((ordered[middle - 1] + ordered[middle]) / 2, 3)


def _rate(summaries: list[dict], predicate) -> float:
    if not summaries:
        return 0.0
    return round(sum(1 for item in summaries if predicate(item)) / len(summaries), 3)


def summarize(payload: dict[str, Any]) -> dict[str, Any]:
    summaries = [item for item in payload.get("summaries") or [] if not item.get("error")]
    errors = [item for item in payload.get("summaries") or [] if item.get("error")]
    totals: dict[str, Any] = {
        "count": len(payload.get("summaries") or []),
        "ok": len(summaries),
        "errors": len(errors),
        "pass_rate": _rate(summaries, lambda s: s.get("status") == "PASSED"),
        "human_rate": _rate(summaries, lambda s: s.get("status") == "WAITING_HUMAN"),
        "cite_ok_rate": _rate(summaries, lambda s: s.get("must_cite_ok") is True),
        "search_degraded_rate": _rate(summaries, lambda s: s.get("search_degraded") is True),
        "grounding_degraded_rate": _rate(summaries, lambda s: s.get("grounding_degraded") is True),
    }
    for key, _label in KEY_METRICS:
        values = _numbers(summaries, key)
        totals[key] = {"mean": _mean(values), "median": _median(values), "n": len(values)}
    return totals


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.3f}".rstrip("0").rstrip(".")
    return str(value)


def render(payload: dict[str, Any], totals: dict[str, Any]) -> str:
    lines = [
        f"### {payload.get('started_at')} · {totals['count']} 篇",
        "",
        f"llm={payload.get('llm_provider')} search={payload.get('search_provider')}",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 完成/等待人工/出错 | {totals['ok']} / "
        f"{int(totals['human_rate'] * totals['ok'])} / {totals['errors']} |",
        f"| 自动通过率 | {totals['pass_rate']:.0%} |",
        f"| 引用数达标率 | {totals['cite_ok_rate']:.0%} |",
        f"| 检索降级率 | {totals['search_degraded_rate']:.0%} |",
        f"| 接地告警率 | {totals['grounding_degraded_rate']:.0%} |",
    ]
    for key, label in KEY_METRICS:
        item = totals[key]
        lines.append(f"| {label}（均值 / 中位） | {_fmt(item['mean'])} / {_fmt(item['median'])} |")
    return "\n".join(lines)


def render_compare(before: dict, after: dict) -> str:
    lines = ["| 指标 | before | after | Δ |", "| --- | --- | --- | --- |"]
    for key, label in KEY_METRICS:
        left = before[key]["mean"]
        right = after[key]["mean"]
        delta = None if left is None or right is None else round(right - left, 3)
        lines.append(f"| {label} | {_fmt(left)} | {_fmt(right)} | {_fmt(delta)} |")
    for key, label in (
        ("pass_rate", "自动通过率"),
        ("cite_ok_rate", "引用数达标率"),
        ("search_degraded_rate", "检索降级率"),
        ("grounding_degraded_rate", "接地告警率"),
    ):
        delta = round(after[key] - before[key], 3)
        lines.append(f"| {label} | {before[key]:.0%} | {after[key]:.0%} | {delta:+.0%} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="汇总金标跑批")
    parser.add_argument("runs", nargs="+", help="一次或两次 run 目录")
    parser.add_argument("--out", default="", help="把 Markdown 写到文件")
    args = parser.parse_args(argv)

    if len(args.runs) not in (1, 2):
        print("需要 1 个或 2 个 run 目录", file=sys.stderr)
        return 2

    payloads = [load_index(Path(item)) for item in args.runs]
    totals = [summarize(payload) for payload in payloads]

    parts = [render(payload, item) for payload, item in zip(payloads, totals, strict=True)]
    if len(payloads) == 2:
        parts.append(render_compare(totals[0], totals[1]))
    markdown = "\n\n".join(parts)

    if args.out:
        Path(args.out).write_text(markdown + "\n", encoding="utf-8")
        print(f"written: {args.out}")
    else:
        print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

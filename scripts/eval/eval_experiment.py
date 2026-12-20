"""把评测行聚合成 LangGraph experiment 报告，并可立即过阈值门禁。

输入 JSONL 每行至少含 ``agent``、``passed``，推荐再带 ``output_mode``、
``status``、``latency_ms``、``error``。真实跑分由显式付费流程提供；本脚本
本身不调模型，适合把 LangSmith 导出结果转成可门禁的稳定报告。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from xing.core.eval_gate import check_experiment_report
from xing.evals.datasets import dataset_name, experiment_name
from xing.evals.metrics import build_experiment_report

ROOT = Path(__file__).resolve().parents[2]


def _load_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{number}: 非法 JSON（{exc}）") from exc
        if not isinstance(value, dict):
            raise ValueError(f"{path}:{number}: 每行必须是 JSON 对象")
        rows.append(value)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 LangGraph experiment 报告")
    parser.add_argument("--agent", required=True)
    parser.add_argument("--prompt-version", required=True)
    parser.add_argument("--dataset", default="")
    parser.add_argument("--rows", required=True, help="评测结果 JSONL")
    parser.add_argument("--out", default="")
    parser.add_argument("--gate", action="store_true", help="生成后按 gate.json 验收")
    args = parser.parse_args(argv)

    rows = _load_rows(Path(args.rows))
    if not rows:
        print("rows 为空", file=sys.stderr)
        return 2
    dataset = args.dataset or dataset_name(args.agent)
    report = build_experiment_report(
        agent=args.agent,
        prompt_version=args.prompt_version,
        dataset=dataset,
        rows=rows,
    )
    out = (
        Path(args.out)
        if args.out
        else (
            ROOT
            / "evals"
            / ".runs"
            / "experiments"
            / experiment_name(args.agent, args.prompt_version)
            / "experiment.json"
        )
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["metrics"], ensure_ascii=False, indent=2))
    if args.gate:
        issues = check_experiment_report(out, ROOT)
        if issues:
            print("experiment gate FAILED:", file=sys.stderr)
            for issue in issues:
                print(f"  - {issue}", file=sys.stderr)
            return 1
        print("experiment gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""AI 质量发布门禁 CLI。

CI 默认运行离线门禁：

    python scripts/eval/eval_gate.py

真实模型跑分只能显式开启（会花钱）：

    XING_ALLOW_PAID_EVALS=1 python scripts/eval/eval_gate.py --run-live
    python scripts/eval/eval_gate.py --report evals/.runs/<ts>/index.json
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from xing.core.eval_gate import check_experiment_report, check_report, offline_gate

ROOT = Path(__file__).resolve().parents[2]


def _latest_run() -> Path | None:
    runs = ROOT / "evals" / ".runs"
    directories = [path for path in runs.iterdir() if path.is_dir()] if runs.exists() else []
    return max(directories, key=lambda path: path.stat().st_mtime, default=None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI 质量发布门禁")
    parser.add_argument("--report", default="", help="检查已有 eval_run index.json")
    parser.add_argument("--experiment", default="", help="检查 LangGraph experiment 报告 JSON")
    parser.add_argument("--run-live", action="store_true", help="显式触发真实模型跑分（花钱）")
    parser.add_argument("--only", default="", help="传给 eval_run 的 slug 过滤")
    parser.add_argument("--limit", type=int, default=None, help="传给 eval_run 的样本上限")
    args = parser.parse_args(argv)

    issues = offline_gate(ROOT)
    if args.run_live:
        if os.environ.get("XING_ALLOW_PAID_EVALS") != "1":
            issues.append("--run-live 需要显式设置 XING_ALLOW_PAID_EVALS=1（真实调用会花钱）")
        else:
            command = [sys.executable, str(ROOT / "scripts" / "eval" / "eval_run.py")]
            if args.only:
                command.extend(["--only", args.only])
            if args.limit is not None:
                command.extend(["--limit", str(args.limit)])
            completed = subprocess.run(command, cwd=ROOT, check=False)
            if completed.returncode != 0:
                issues.append(f"eval_run 退出码 {completed.returncode}")
            else:
                latest = _latest_run()
                if latest is None:
                    issues.append("eval_run 未产生 evals/.runs/ 产物")
                else:
                    issues.extend(check_report(latest / "index.json", ROOT))

    if args.report:
        issues.extend(check_report(Path(args.report).resolve(), ROOT))
    if args.experiment:
        issues.extend(check_experiment_report(Path(args.experiment).resolve(), ROOT))

    if issues:
        print("AI quality gate FAILED:", file=sys.stderr)
        for issue in issues:
            print(f"  - {issue}", file=sys.stderr)
        return 1
    mode = "offline contract"
    if args.report:
        mode += " + report"
    if args.experiment:
        mode += " + experiment"
    print(f"AI quality gate passed ({mode})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

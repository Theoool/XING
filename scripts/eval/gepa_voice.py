"""GEPA 离线种子：从已确认反馈里挖规则候选，输出 Pareto 前沿。

不写档案，不改 prompt。默认要求 ``CONSUMED >= 200``；低于门槛只报告
readiness —— 这是文档里写死的条件，不是脚本偷懒。

用法：
    python scripts/eval/gepa_voice.py --workspace-id <uuid>
    python scripts/eval/gepa_voice.py --workspace-id <uuid> --force --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
from uuid import UUID

from xing.db.worker import privileged_worker_session
from xing.services import voice_service
from xing.style import gepa, measure


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="GEPA voice rule mining")
    parser.add_argument("--workspace-id", required=True)
    parser.add_argument("--min-consumed", type=int, default=200)
    parser.add_argument("--limit", type=int, default=2000)
    parser.add_argument("--force", action="store_true", help="低于门槛也运行（实验用）")
    parser.add_argument("--json", action="store_true")
    return parser


async def _run(args: argparse.Namespace) -> dict:
    workspace_id = UUID(args.workspace_id)
    async with privileged_worker_session() as session:
        events = await voice_service.list_feedback(
            session,
            workspace_id=workspace_id,
            status="CONSUMED",
            limit=args.limit,
        )
        samples = await voice_service.sample_texts(
            session, workspace_id=workspace_id
        )

    event_dicts = [
        {"signal": event.signal, "confidence": float(event.confidence)}
        for event in events
    ]
    weights = gepa.signal_weights(event_dicts)
    fingerprint = measure.aggregate([measure.analyze(text) for text in samples])
    candidates = gepa.mine(weights)
    scored = [gepa.score(candidate, weights, fingerprint) for candidate in candidates]
    front = gepa.pareto(scored)

    ready = len(events) >= args.min_consumed and len(samples) >= 5
    return {
        "workspace_id": str(workspace_id),
        "ready": ready or args.force,
        "consumed_events": len(events),
        "min_consumed": args.min_consumed,
        "samples": len(samples),
        "signals": [
            {"signal": signal, "weight": round(weight, 3)}
            for signal, weight in sorted(weights.items(), key=lambda item: -item[1])
        ],
        "candidates": len(scored),
        "pareto": front,
    }


def _print_human(report: dict) -> None:
    print(f"workspace: {report['workspace_id']}")
    print(
        f"consumed events: {report['consumed_events']} / {report['min_consumed']} "
        f"(samples={report['samples']})"
    )
    if not report["ready"]:
        print("not ready: 继续积累 CONSUMED 事件，或加 --force 做实验。")
        return
    print("signals:")
    for item in report["signals"]:
        print(f"  - {item['signal']}: {item['weight']}")
    print(f"pareto front ({len(report['pareto'])}):")
    for item in report["pareto"][:8]:
        print(
            f"  score={item['score']} coverage={item['coverage']} "
            f"conflict={item['conflict']} compactness={item['compactness']}"
        )
        for rule in item["rules"]:
            print(f"    · {rule}")


def main() -> int:
    args = _parser().parse_args()
    report = asyncio.run(_run(args))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

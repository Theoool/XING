"""按用户真实去向给发现页推荐排序打分（离线评测，不调模型）。

这是推荐链路用的「尺子」：读工作区在时间窗口内的线索判定与当前推荐结果，
算 precision@k / recall@k / nDCG@k / MRR 与线索处置漏斗，输出 JSON 留档。
标签是用户自己的动作（推进选题 / 调研中 / 存下 / 忽略），不另造金标，所以越用越准。

用法（需要可连的 Postgres，建议在 api 容器或本机 .venv 下）：

    python scripts/eval/eval_recommendations.py --workspace <uuid> --hours 168
    python scripts/eval/eval_recommendations.py --hours 72 --limit 20

不指定 ``--workspace`` 时选窗口内判定数最多的工作区。输出写到
``evals/.runs/rec-<ts>/report.json``（已 gitignore），同时打印摘要。
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.db.worker import privileged_worker_session, dispose
from xing.models.lead import LeadVerdict
from xing.services import brief_service, recommendation_service
from xing.services.ranking_eval import (
    evaluate_ranking,
    funnel_rates,
    grade_for_status,
)

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "evals" / ".runs"
K_VALUES = (3, 5, 10)


async def _pick_workspace(session: AsyncSession, *, cutoff: datetime) -> UUID | None:
    return await session.scalar(
        select(LeadVerdict.workspace_id)
        .where(LeadVerdict.judged_at >= cutoff)
        .group_by(LeadVerdict.workspace_id)
        .order_by(func.count().desc())
        .limit(1)
    )


async def evaluate(
    session: AsyncSession, *, workspace_id: UUID, hours: int, limit: int
) -> dict[str, Any]:
    brief = await brief_service.get_brief(session, workspace_id)
    cutoff = datetime.now(UTC) - timedelta(hours=hours)
    verdicts = (
        await session.execute(
            select(LeadVerdict).where(
                LeadVerdict.workspace_id == workspace_id,
                LeadVerdict.brief_version == brief.version,
                LeadVerdict.clue_index == 0,
                LeadVerdict.judged_at >= cutoff,
            )
        )
    ).scalars().all()

    status_counts: dict[str, int] = {}
    relevance: dict[str, float] = {}
    for verdict in verdicts:
        status_counts[verdict.status] = status_counts.get(verdict.status, 0) + 1
        event_id = str(verdict.event_id)
        grade = grade_for_status(verdict.status)
        if grade is not None:
            relevance[event_id] = max(relevance.get(event_id, 0.0), grade)
        else:
            relevance.setdefault(event_id, 0.0)

    recommendations = await recommendation_service.build_recommendations(
        session, workspace_id=workspace_id, limit=limit
    )
    ranked_ids = [str(item.event_id) for item in recommendations if item.event_id is not None]
    metrics = evaluate_ranking(ranked_ids, relevance, k_values=K_VALUES)
    funnel = funnel_rates(status_counts)

    by_source: dict[str, int] = {}
    for item in recommendations:
        by_source[item.source] = by_source.get(item.source, 0) + 1

    rows = [
        {
            "rank": index,
            "source": item.source,
            "id": item.id,
            "event_id": str(item.event_id) if item.event_id else None,
            "title": item.title,
            "score": item.score,
            "fit_score": item.fit_score,
            "momentum_score": item.momentum_score,
            "tier": item.tier,
            "action": item.action,
            "verdict_status": item.verdict_status,
            "outcome_grade": relevance.get(str(item.event_id)) if item.event_id else None,
        }
        for index, item in enumerate(recommendations, start=1)
    ]

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "workspace_id": str(workspace_id),
        "brief_version": brief.version,
        "window_hours": hours,
        "limit": limit,
        "metrics": metrics,
        "funnel": funnel,
        "ranked_by_source": by_source,
        "ranked": rows,
        "notes": [
            "标签取用户对线索的实际处置状态：TOPIC=3 / RESEARCHING=2 / SAVED=1 / IGNORED=0 / NEW=0",
            "precision@k 分母取实际返回条数；无正例或无返回时对应指标为 null",
            "判定时间取 judged_at；状态后续变化没有单独时间戳，按当前状态归档",
        ],
    }


def _print_summary(report: dict[str, Any]) -> None:
    metrics = report["metrics"]
    funnel = report["funnel"]
    print(
        f"workspace={report['workspace_id']} brief={report['brief_version']} "
        f"window={report['window_hours']}h"
    )
    print(
        f"线索判定 {funnel['total']} 条：采纳 {funnel['adopted']}（{funnel['adoption_rate']}）"
        f" 忽略 {funnel['ignored']}（{funnel['ignore_rate']}）"
        f" 未处理 {funnel['pending']}"
    )
    print(f"推荐位 {metrics['ranked']} 条，正例 {metrics['relevant']} 条")
    for key in sorted(k for k in metrics if "@" in k):
        print(f"  {key:14s} {metrics[key]}")
    print(f"  {'mrr':14s} {metrics['mrr']}")
    print("排名：")
    for row in report["ranked"]:
        status = row["verdict_status"] or "-"
        print(
            f"  {row['rank']:2d}. [{row['source']:5s}] {row['score']:.3f} "
            f"{row['title'][:36]} ({status})"
        )


async def main() -> int:
    parser = argparse.ArgumentParser(description="按用户实际去向评测发现页推荐排序")
    parser.add_argument("--workspace", type=UUID, default=None)
    parser.add_argument("--hours", type=int, default=168)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    async with privileged_worker_session() as session:
        cutoff = datetime.now(UTC) - timedelta(hours=args.hours)
        workspace_id = args.workspace or await _pick_workspace(session, cutoff=cutoff)
        if workspace_id is None:
            print("窗口内没有任何线索判定，无法评测（先让发现页判定一批线索）。")
            return 2
        report = await evaluate(
            session, workspace_id=workspace_id, hours=args.hours, limit=args.limit
        )

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = args.out or (RUNS / f"rec-{stamp}" / "report.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _print_summary(report)
    print(f"report: {out_path}")
    return 0


if __name__ == "__main__":

    async def _amain() -> int:
        try:
            return await main()
        finally:
            await dispose()

    raise SystemExit(asyncio.run(_amain()))

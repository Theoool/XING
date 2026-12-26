"""Lazy fetch 可行性 benchmark。

只读：抓取网页、调用判定模型，但**不写数据库**。
用法：
    python scripts/dev/lazy_fetch_spike.py --workspace <uuid> --sample 200 --fallback 20
"""

from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID

from sqlalchemy import select

from xing.db.worker import privileged_worker_session
from xing.models.event import LEAD_SOURCE_TYPES, ExternalEvent
from xing.retrieval.fetch import fetch_full_text
from xing.services import brief_service, lead_service


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * ratio))))
    return ordered[index]


async def load_events(workspace_id: UUID, hours: int) -> list[ExternalEvent]:
    cutoff = datetime.now(UTC) - timedelta(hours=hours)
    async with privileged_worker_session() as session:
        rows = (
            await session.execute(
                select(ExternalEvent)
                .where(
                    ExternalEvent.workspace_id == workspace_id,
                    ExternalEvent.discovered_at >= cutoff,
                    ExternalEvent.source_type.in_(LEAD_SOURCE_TYPES),
                    ExternalEvent.url.isnot(None),
                    ExternalEvent.fetch_status.in_(("SUMMARY_ONLY", "ERROR")),
                )
                .order_by(ExternalEvent.discovered_at.desc())
                .limit(2500)
            )
        ).scalars().all()
    return list(rows)


def stratified_sample(events: list[ExternalEvent], limit: int) -> list[ExternalEvent]:
    """按 source_platform / source_type 分层，避免被新华社、虎嗅一类高频源占满。"""
    buckets: dict[str, list[ExternalEvent]] = defaultdict(list)
    for event in events:
        key = event.source_platform or event.source_type or "UNKNOWN"
        buckets[key].append(event)

    rng = random.Random(42)
    picked: list[ExternalEvent] = []
    per_bucket = max(4, min(50, limit // max(1, len(buckets))))
    for key in sorted(buckets):
        rows = buckets[key]
        if len(rows) > per_bucket:
            rows = rng.sample(rows, per_bucket)
        picked.extend(rows)

    picked.sort(key=lambda item: item.discovered_at, reverse=True)
    return picked[:limit]


async def fetch_one(event: ExternalEvent, sem: asyncio.Semaphore) -> dict:
    async with sem:
        started = time.perf_counter()
        result = await fetch_full_text(event.url or "", timeout=10.0)
        elapsed = time.perf_counter() - started
        return {
            "event_id": str(event.id),
            "title": event.title,
            "url": event.url,
            "domain": urlparse(event.url or "").netloc,
            "source_type": event.source_type,
            "source_platform": event.source_platform,
            "source_kind": event.source_kind,
            "status": result.status,
            "chars": len(result.text or ""),
            "latency_s": round(elapsed, 3),
        }


async def fallback_judge(events: list[ExternalEvent], workspace_id: UUID, limit: int) -> list[dict]:
    """无全文时，验证 title/summary 能否产出可核验线索。"""
    if not events:
        return []
    async with privileged_worker_session() as session:
        brief = await brief_service.get_brief(session, workspace_id)
    sem = asyncio.Semaphore(3)
    picked = events[:limit]

    async def one(event: ExternalEvent) -> dict:
        async with sem:
            verdict = await lead_service._judge_one(brief, event, sem)  # noqa: SLF001
            return {
                "event_id": str(event.id),
                "title": event.title,
                "tier": verdict.tier if verdict else None,
                "has_evidence": bool(verdict and verdict.evidence),
                "evidence_field": verdict.evidence_field if verdict else None,
                "reason": verdict.reason if verdict else "NO_VALID_VERDICT",
            }

    return await asyncio.gather(*(one(event) for event in picked))


def write_report(
    path: Path,
    *,
    workspace_id: UUID,
    sample: list[dict],
    fallback: list[dict],
) -> None:
    statuses = Counter(item["status"] for item in sample)
    latencies = [item["latency_s"] for item in sample]
    by_platform: dict[str, list[dict]] = defaultdict(list)
    for item in sample:
        by_platform[item["source_platform"] or item["source_type"] or "UNKNOWN"].append(item)
    domain_fail = Counter(item["domain"] for item in sample if item["status"] != "FULL")

    lines: list[str] = []
    lines.append("# Lazy fetch 可行性报告\n")
    lines.append(f"> 工作区：`{workspace_id}`  ")
    lines.append(f"> 生成时间：{datetime.now(UTC).isoformat()}\n")
    lines.append("## 总览\n")
    lines.append(f"- 样本：{len(sample)} 条")
    lines.append(f"- 抓取成功（FULL）：{statuses.get('FULL', 0)} 条")
    lines.append(f"- 成功率：{statuses.get('FULL', 0) / max(1, len(sample)):.1%}")
    lines.append(f"- p50：{percentile(latencies, 0.5):.2f}s")
    lines.append(f"- p95：{percentile(latencies, 0.95):.2f}s")
    lines.append(f"- 平均：{statistics.fmean(latencies):.2f}s\n" if latencies else "- 平均：0s\n")
    lines.append("## fetch_status 分布\n")
    lines.append("| 状态 | 数量 |")
    lines.append("|---|---:|")
    for status, count in statuses.most_common():
        lines.append(f"| `{status}` | {count} |")
    lines.append("\n## 按来源平台\n")
    lines.append("| 平台 | 样本 | FULL | 成功率 | p95 |")
    lines.append("|---|---:|---:|---:|---:|")
    for platform, rows in sorted(by_platform.items(), key=lambda pair: len(pair[1]), reverse=True):
        full = sum(1 for row in rows if row["status"] == "FULL")
        p95 = percentile([row["latency_s"] for row in rows], 0.95)
        rate = full / max(1, len(rows))
        lines.append(
            f"| {platform} | {len(rows)} | {full} | {rate:.0%} | {p95:.2f}s |"
        )
    lines.append("\n## 失败域名 Top 10\n")
    if domain_fail:
        for domain, count in domain_fail.most_common(10):
            lines.append(f"- `{domain}`：{count}")
    else:
        lines.append("- 无")
    lines.append("\n## Title / Summary 兜底验证\n")
    if fallback:
        tiers = Counter(str(item["tier"] or "NONE") for item in fallback)
        evidence = sum(1 for item in fallback if item["has_evidence"])
        lines.append(f"- 样本：{len(fallback)} 条")
        lines.append(f"- 有可核验证据：{evidence} 条（{evidence / len(fallback):.0%}）")
        lines.append(f"- tier 分布：{dict(tiers)}")
        lines.append("\n| 标题 | tier | 有证据 | 原因 |")
        lines.append("|---|---|---|---|")
        for item in fallback:
            lines.append(
                f"| {item['title'][:45].replace('|', '\\|')} | {item['tier']} | "
                f"{'是' if item['has_evidence'] else '否'} | {item['reason'] or ''} |"
            )
    else:
        lines.append("- 无样本")
    lines.append("\n## 结论\n")
    success = statuses.get("FULL", 0) / max(1, len(sample))
    lines.append(f"- 本轮抓取成功率：**{success:.1%}**")
    lines.append(f"- p95：**{percentile(latencies, 0.95):.2f}s**")
    if fallback:
        rate = sum(1 for item in fallback if item["has_evidence"]) / len(fallback)
        lines.append(f"- title/summary 兜底可核验率：**{rate:.1%}**")
    lines.append("\n> 本报告只读生成，不写入 external_events。")
    path.write_text("\n".join(lines), encoding="utf-8")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--hours", type=int, default=48)
    parser.add_argument("--sample", type=int, default=200)
    parser.add_argument("--fallback", type=int, default=20)
    parser.add_argument("--out", default="docs/archive/analysis/lazy_fetch_spike.md")
    args = parser.parse_args()

    workspace_id = UUID(args.workspace)
    events = await load_events(workspace_id, args.hours)
    picked = stratified_sample(events, args.sample)
    sem = asyncio.Semaphore(4)
    results = await asyncio.gather(*(fetch_one(event, sem) for event in picked))

    by_id = {str(event.id): event for event in picked}
    no_full = [
        by_id[item["event_id"]]
        for item in results
        if item["status"] != "FULL"
    ][: args.fallback]
    fallback = await fallback_judge(no_full, workspace_id, args.fallback)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    write_report(out, workspace_id=workspace_id, sample=results, fallback=fallback)
    print(f"report: {out}")
    print(f"sample={len(results)} full={sum(1 for r in results if r['status'] == 'FULL')}")
    print(f"fallback={len(fallback)} evidence={sum(1 for f in fallback if f['has_evidence'])}")


if __name__ == "__main__":
    asyncio.run(main())

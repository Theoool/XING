"""离线验证发现页匹配算法：候选缩减、耗时、缓存判定的召回/拒绝情况。

不调用判决模型，只复用已有 lead_verdicts 作为回归代理标签：

* tier=topic（且非 IGNORED）是匹配线的正例；
* tier=none 是明确负例；
* tier=material 不进入匹配线，单独统计保留率；
* 未判事件不计入优劣，只报告覆盖率。

用法（在 api 容器或连接数据库的本地环境）：

    python scripts/eval/eval_lead_matching.py --workspace <uuid> --hours 168
    python scripts/eval/eval_lead_matching.py --limit 12 --skip-semantic
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.db.worker import privileged_worker_session, dispose
from xing.models.lead import LeadVerdict, WorkspaceBrief
from xing.services import lead_relevance, lead_service
from xing.services.hotlist_candidates import HotlistCandidateEvent

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "evals" / ".runs"


def _percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * ratio)))
    return round(float(ordered[position]), 4)


def _group_label(group: lead_service.StoryGroup, verdict_by_event: dict[UUID, LeadVerdict]) -> str:
    verdicts = [
        verdict_by_event[event.id]
        for event in group.members
        if event.id in verdict_by_event
    ]
    if not verdicts:
        return "unjudged"
    if any(v.tier == "topic" and v.status != "IGNORED" for v in verdicts):
        return "topic"
    if any(v.status == "IGNORED" for v in verdicts):
        return "ignored"
    if any(v.tier == "material" for v in verdicts):
        return "material"
    if any(v.tier == "none" for v in verdicts):
        return "none"
    return "other"


def _group_has_hotlist(group: lead_service.StoryGroup) -> bool:
    return any(isinstance(event, HotlistCandidateEvent) for event in group.members)


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


async def _pick_workspace(session: AsyncSession, *, cutoff: datetime) -> UUID | None:
    recent = await session.scalar(
        select(LeadVerdict.workspace_id)
        .where(LeadVerdict.judged_at >= cutoff)
        .group_by(LeadVerdict.workspace_id)
        .order_by(func.count().desc())
        .limit(1)
    )
    if recent is not None:
        return recent
    return await session.scalar(
        select(WorkspaceBrief.workspace_id)
        .where(WorkspaceBrief.is_active.is_(True))
        .order_by(WorkspaceBrief.created_at.desc())
        .limit(1)
    )


async def _active_brief(session: AsyncSession, workspace_id: UUID) -> WorkspaceBrief | None:
    return await session.scalar(
        select(WorkspaceBrief).where(
            WorkspaceBrief.workspace_id == workspace_id,
            WorkspaceBrief.is_active.is_(True),
        )
    )


async def evaluate(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    hours: int,
    limit: int,
    skip_semantic: bool = False,
) -> dict[str, Any]:
    brief = await _active_brief(session, workspace_id)
    if brief is None:
        raise ValueError("工作区没有生效判据，先在运营页编译战略/画像判据")

    started = time.perf_counter()
    rows = await lead_service.load_candidates(
        session,
        workspace_id,
        hours=hours,
        limit=settings.lead_match_candidate_limit,
    )
    load_candidates_ms = round((time.perf_counter() - started) * 1000, 1)
    external_count = sum(
        1 for event, _source in rows if not isinstance(event, HotlistCandidateEvent)
    )
    hotlist_count = len(rows) - external_count
    embedded_count = sum(
        1 for event, _source in rows if getattr(event, "embedding", None) is not None
    )

    started = time.perf_counter()
    groups = await lead_service.build_groups_for(session, rows)
    grouping_ms = round((time.perf_counter() - started) * 1000, 1)

    started = time.perf_counter()
    ctx = await lead_relevance.load_context(
        session,
        workspace_id=workspace_id,
        corpus=lead_relevance.corpus_texts(rows),
    )
    if not skip_semantic:
        await lead_relevance.prepare_semantic(
            session, ctx, [group.representative for group in groups]
        )
    context_ms = round((time.perf_counter() - started) * 1000, 1)

    started = time.perf_counter()
    pairs = lead_service.match_pool_by_relevance(
        groups, ctx, cap=settings.lead_match_pool_cap
    )
    prefilter_ms = round((time.perf_counter() - started) * 1000, 1)
    pool_groups = [group for group, _score in pairs]
    legacy_pool = lead_service.match_pool(
        groups, brief, cap=settings.lead_match_pool_cap, fill=limit
    )

    verdicts = (
        await session.execute(
            select(LeadVerdict).where(
                LeadVerdict.workspace_id == workspace_id,
                LeadVerdict.brief_version == brief.version,
                LeadVerdict.clue_index == 0,
            )
        )
    ).scalars().all()
    verdict_by_event = {verdict.event_id: verdict for verdict in verdicts}

    label_by_group = {
        group.representative.id: _group_label(group, verdict_by_event) for group in groups
    }
    all_counts = Counter(label_by_group.values())
    pool_counts = Counter(label_by_group[group.representative.id] for group in pool_groups)
    legacy_counts = Counter(label_by_group[group.representative.id] for group in legacy_pool)

    scores = [score.personal_fit for _group, score in pairs]
    semantic_scores = [score.semantic for _group, score in pairs if score.semantic is not None]

    topic_total = all_counts.get("topic", 0)
    none_total = all_counts.get("none", 0)
    material_total = all_counts.get("material", 0)
    checks: dict[str, dict[str, Any]] = {
        "candidate_bound": {
            "value": len(rows),
            "threshold": f"<= {settings.lead_match_candidate_limit + 1000}",
            "pass": len(rows) <= settings.lead_match_candidate_limit + 1000,
        },
        "pool_cap": {
            "value": len(pool_groups),
            "threshold": f"<= {settings.lead_match_pool_cap}",
            "pass": len(pool_groups) <= settings.lead_match_pool_cap,
        },
        "prefilter_latency_ms": {
            "value": prefilter_ms,
            "threshold": "<= 3000",
            "pass": prefilter_ms <= 3000,
        },
        "topic_retention": {
            "value": _ratio(pool_counts.get("topic", 0), topic_total),
            "detail": f"{pool_counts.get('topic', 0)} / {topic_total}",
            "threshold": ">= 0.80（代理标签 >= 5 条时判定）",
            "pass": None if topic_total < 5 else pool_counts.get("topic", 0) / topic_total >= 0.80,
        },
        "none_rejection": {
            "value": _ratio(none_total - pool_counts.get("none", 0), none_total),
            "detail": f"{none_total - pool_counts.get('none', 0)} / {none_total}",
            "threshold": ">= 0.50（代理标签 >= 5 条时判定）",
            "pass": None
            if none_total < 5
            else (none_total - pool_counts.get("none", 0)) / none_total >= 0.50,
        },
        "hotlist_enabled": {
            "value": hotlist_count,
            "pass": hotlist_count > 0 if hotlist_count else None,
        },
    }
    evaluated_checks = [item["pass"] for item in checks.values() if item["pass"] is not None]
    feasible = all(evaluated_checks) if evaluated_checks else None

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "workspace_id": str(workspace_id),
        "brief_version": brief.version,
        "window_hours": hours,
        "limit": limit,
        "semantic_enabled": not skip_semantic,
        "counts": {
            "raw_candidates": len(rows),
            "external_events": external_count,
            "hotlist_candidates": hotlist_count,
            "embedded_candidates": embedded_count,
            "story_groups": len(groups),
            "groups_with_hotlist": sum(1 for group in groups if _group_has_hotlist(group)),
            "match_pool": len(pool_groups),
            "match_pool_with_hotlist": sum(1 for group in pool_groups if _group_has_hotlist(group)),
            "legacy_match_pool": len(legacy_pool),
            "verdicts_for_brief": len(verdicts),
        },
        "semantic_coverage": _ratio(embedded_count, len(rows)),
        "latency_ms": {
            "load_candidates": load_candidates_ms,
            "grouping": grouping_ms,
            "context_and_semantic": context_ms,
            "prefilter": prefilter_ms,
            "total_without_judge": round(
                load_candidates_ms + grouping_ms + context_ms + prefilter_ms, 1
            ),
        },
        "score_distribution": {
            "personal_fit_p50": _percentile(scores, 0.5),
            "personal_fit_p90": _percentile(scores, 0.9),
            "personal_fit_max": _percentile(scores, 1.0),
            "semantic_p50": _percentile(semantic_scores, 0.5),
            "semantic_count": len(semantic_scores),
        },
        "labels": {
            "all_groups": dict(all_counts),
            "match_pool": dict(pool_counts),
            "legacy_match_pool": dict(legacy_counts),
            "topic_retention_rate": _ratio(pool_counts.get("topic", 0), topic_total),
            "none_rejection_rate": _ratio(
                none_total - pool_counts.get("none", 0), none_total
            ),
            "material_retention_rate": _ratio(
                pool_counts.get("material", 0), material_total
            ),
            "pool_topic_precision_proxy": _ratio(
                pool_counts.get("topic", 0),
                pool_counts.get("topic", 0) + pool_counts.get("none", 0),
            ),
            "legacy_topic_retention_rate": _ratio(
                legacy_counts.get("topic", 0), topic_total
            ),
            "legacy_none_rejection_rate": _ratio(
                none_total - legacy_counts.get("none", 0), none_total
            ),
        },
        "checks": checks,
        "feasible": feasible,
        "notes": [
            "这是无模型调用的离线代理验证；标签复用已有 lead_verdicts，不是人工金标。",
            "topic 作为正例、none 作为负例；material 不进入匹配线但单独看保留率。",
            "prefilter_latency_ms 只测匹配预筛，不包含模型判决和语义向量首次网络调用。",
            "匹配窗口默认 168 小时；候选上限与匹配池上限由 settings.lead_match_* 控制。",
            "热点/热榜是否被保留由同一套 score_lead 口径决定；热榜虚拟候选没有向量时走词表路径。",
        ],
    }



def synthetic_report(*, limit: int = 120) -> dict[str, Any]:
    """固定种子的 4000 条噪声压力样本，验证预筛选择性与耗时（非真实质量金标）。"""
    terms = ["地铁", "通勤", "体检", "租房", "外卖", "算法", "父母"]
    noise_templates = [
        "某综艺节目第 {i} 期今晚播出",
        "足球联赛第 {i} 轮赛后采访",
        "手机新品发布会第 {i} 场亮点汇总",
        "演唱会门票第 {i} 批开售",
        "周末电影票房第 {i} 日报",
        "新款汽车试驾体验第 {i} 篇",
        "游戏版本更新公告第 {i} 号",
    ]
    now = datetime.now(UTC)
    groups: list[lead_service.StoryGroup] = []
    positive_ids: set[UUID] = set()
    for index in range(100):
        term = terms[index % len(terms)]
        event = SimpleNamespace(
            id=uuid4(),
            title=f"{term}现场：一个普通人的第 {index + 1} 次经历",
            summary=None,
            url=f"https://example.test/relevant/{index}",
            discovered_at=now,
            source_published_at=now,
            feed_kind=None,
            heat_rank=None,
            source_type="RSS",
            source_kind="MEDIA",
            embedding=None,
        )
        positive_ids.add(event.id)
        groups.append(
            lead_service.StoryGroup(
                representative=event,
                members=[event],
                sources={event.id: "合成相关源"},
                weights=[0.6],
                heat=0.2,
            )
        )
    for index in range(3900):
        title = noise_templates[index % len(noise_templates)].format(i=index + 1)
        event = SimpleNamespace(
            id=uuid4(),
            title=title,
            summary=None,
            url=f"https://example.test/noise/{index}",
            discovered_at=now,
            source_published_at=now,
            feed_kind=None,
            heat_rank=None,
            source_type="RSS",
            source_kind="MEDIA",
            embedding=None,
        )
        groups.append(
            lead_service.StoryGroup(
                representative=event,
                members=[event],
                sources={event.id: "合成噪声源"},
                weights=[0.6],
                heat=1.0,
            )
        )

    ctx = lead_relevance.LeadContext(
        has_profile=True,
        has_strategy=True,
        brief_terms={term: 0.25 for term in terms},
        strategy_terms=set(terms),
        profile_terms=set(terms),
        corpus=lead_relevance.build_corpus([group.representative.title for group in groups]),
    )
    started = time.perf_counter()
    picked = lead_service.match_pool_by_relevance(groups, ctx, cap=limit)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    picked_ids = {group.representative.id for group, _score in picked}
    retained_positive = len(picked_ids & positive_ids)
    retained_noise = len(picked_ids - positive_ids)
    return {
        "dataset": "synthetic_4000_seeded",
        "total_groups": len(groups),
        "relevant_groups": len(positive_ids),
        "noise_groups": len(groups) - len(positive_ids),
        "pool_limit": limit,
        "pool_size": len(picked_ids),
        "retained_relevant": retained_positive,
        "retained_noise": retained_noise,
        "recall": _ratio(retained_positive, len(positive_ids)),
        "noise_rejection": _ratio(
            len(groups) - len(positive_ids) - retained_noise,
            len(groups) - len(positive_ids),
        ),
        "pool_precision": _ratio(retained_positive, len(picked_ids)),
        "prefilter_ms": elapsed_ms,
        "note": "固定种子合成样本，只验证机制与复杂度，不替代真实业务标签评测。",
    }


def _print_summary(report: dict[str, Any]) -> None:
    counts = report["counts"]
    labels = report["labels"]
    latency = report["latency_ms"]
    print(
        f"workspace={report['workspace_id']} brief={report['brief_version']} "
        f"window={report['window_hours']}h"
    )
    print(
        f"候选 {counts['raw_candidates']}（外部 {counts['external_events']} / "
        f"热榜 {counts['hotlist_candidates']}）"
        f" → 故事组 {counts['story_groups']} → 匹配池 {counts['match_pool']}"
        f"（热榜相关组 {counts['match_pool_with_hotlist']}）"
    )
    print(
        f"耗时 ms：候选 {latency['load_candidates']} / 归并 {latency['grouping']} / "
        f"上下文 {latency['context_and_semantic']} / 预筛 {latency['prefilter']} / "
        f"合计 {latency['total_without_judge']}"
    )
    print(
        f"代理召回：topic 保留 {labels['topic_retention_rate']}，"
        f"none 拒绝 {labels['none_rejection_rate']}，"
        f"material 保留 {labels['material_retention_rate']}"
    )
    print(f"匹配池标签：{labels['match_pool']}；feasible={report['feasible']}")


async def main() -> int:
    parser = argparse.ArgumentParser(description="验证发现页匹配算法的候选质量与耗时")
    parser.add_argument("--workspace", type=UUID, default=None)
    parser.add_argument("--hours", type=int, default=settings.lead_match_window_hours)
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--skip-semantic", action="store_true")
    parser.add_argument("--synthetic", action="store_true", help="只跑固定种子的合成压力样本")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    if args.synthetic:
        synthetic = synthetic_report(limit=120)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        out_path = args.out or (RUNS / f"match-synthetic-{stamp}" / "report.json")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(synthetic, ensure_ascii=False, indent=2) + chr(10),
            encoding="utf-8",
        )
        print(json.dumps(synthetic, ensure_ascii=False, indent=2))
        print(f"report: {out_path}")
        return 0

    async with privileged_worker_session() as session:
        cutoff = datetime.now(UTC) - timedelta(hours=args.hours)
        workspace_id = args.workspace or await _pick_workspace(session, cutoff=cutoff)
        if workspace_id is None:
            print("没有可评测的工作区：需要至少一个生效判据或线索判定")
            return 2
        try:
            report = await evaluate(
                session,
                workspace_id=workspace_id,
                hours=args.hours,
                limit=args.limit,
                skip_semantic=args.skip_semantic,
            )
        except ValueError as exc:
            print(str(exc))
            return 2

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_path = args.out or (RUNS / f"match-{stamp}" / "report.json")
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

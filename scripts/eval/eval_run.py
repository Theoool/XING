"""跑金标：把 evals/golden 下的选题各走一遍编辑流程，留下可比较的指标。

这不是 CI 测试。它真的调模型、真的检索、真的花钱 —— 目的只有一个：
用真实产出校准 G3 / G6 / G7 的阈值，而不是在代码里拍一个看着顺眼的数。

用法（仓库根目录，容器内外都可以，需要真实 key）：

    python scripts/eval/eval_run.py                 # 全部金标（2026-12-24 起 23 条）
    python scripts/eval/eval_run.py --limit 2       # 先跑两个验脚本
    python scripts/eval/eval_run.py --only ai-pilot-to-production

输出：

    evals/.runs/<ts>/index.json
    evals/.runs/<ts>/<slug>/summary.json

``llm_provider`` 或 ``search_provider`` 是 stub 时脚本拒绝运行：假模型 + 假检索
跑出来的指标没有校准价值，只会让人误以为阈值已经验证过。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from xing.core.config import settings
from xing.db.worker import privileged_worker_session, dispose
from xing.models.content import Content, ContentVersion
from xing.models.editorial import EditorialRun
from xing.models.evidence import Claim, ClaimEvidence
from xing.models.runtime import AgentRun
from xing.models.topic import Topic, TopicStatus
from xing.services import editorial_service
from xing.worker import runner

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "evals" / "golden"
RUNS = ROOT / "evals" / ".runs"

MAX_LOOPS = 120
LOOP_SLEEP = 2.0
MAX_TOPIC_SECONDS = 900.0
TERMINAL = {"PASSED", "WAITING_HUMAN", "FAILED"}


def load_golden(only: set[str] | None, limit: int | None) -> list[tuple[dict, dict]]:
    items: list[tuple[dict, dict]] = []
    for folder in sorted(GOLDEN.iterdir()):
        if not folder.is_dir():
            continue
        meta = json.loads((folder / "topic.json").read_text(encoding="utf-8"))
        if only and meta["slug"] not in only:
            continue
        expected = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
        items.append((meta, expected))
    if limit is not None:
        items = items[:limit]
    return items


async def _bootstrap() -> tuple[UUID, UUID]:
    admin = create_async_engine(settings.migration_database_url)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'eval-runner') returning id"
                ),
                {"email": f"eval-{uuid4()}@x.test"},
            )
        ).scalar_one()
        workspace_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) values ('eval', :uid) returning id"
                ),
                {"uid": user_id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into workspace_members (workspace_id, user_id, role) "
                "values (:ws, :uid, 'OWNER')"
            ),
            {"ws": workspace_id, "uid": user_id},
        )
    await admin.dispose()
    return workspace_id, user_id


async def _create_topic(workspace_id: UUID, meta: dict) -> UUID:
    async with privileged_worker_session() as session:
        topic = Topic(
            workspace_id=workspace_id,
            title=meta["title"],
            description=meta.get("angle"),
            status=TopicStatus.CANDIDATE,
            brief={
                "angle": meta.get("angle") or "",
                "audience": meta.get("audience") or "",
                "must_cover": meta.get("must_cover") or [],
                "source_hint": meta.get("source_hint") or "",
                "content_type": meta.get("content_type") or "ARTICLE",
                "eval_slug": meta["slug"],
            },
        )
        session.add(topic)
        await session.commit()
        return topic.id


async def _drive(run_id: UUID, *, workspace_id: UUID, user_id: UUID) -> str:
    """推进到终态：通过、等人、或失败。返回最后看到的 status。"""
    started = time.monotonic()
    status = "RUNNING"
    for _ in range(MAX_LOOPS):
        async with privileged_worker_session() as session:
            run = await session.get(EditorialRun, run_id)
            if run is None:
                return "MISSING"
            status = run.status
        if status in TERMINAL:
            return status
        if time.monotonic() - started > MAX_TOPIC_SECONDS:
            return "TIMEOUT"

        outcome = await runner.claim_and_run(worker_id="eval", workspace_id=workspace_id)
        if outcome is not None:
            continue

        async with privileged_worker_session() as session:
            _, decision, _ = await editorial_service.advance(
                session, workspace_id=workspace_id, user_id=user_id, run_id=run_id
            )
        if decision.action in {"finish", "ask_human"}:
            return "PASSED" if decision.action == "finish" else "WAITING_HUMAN"
        # wait = 有任务但暂时不可领取（退避重试），给它一点时间。
        await asyncio.sleep(LOOP_SLEEP)
    return "LOOP_LIMIT"


async def _collect(*, workspace_id: UUID, topic_id: UUID, run_id: UUID) -> dict[str, Any]:
    async with privileged_worker_session() as session:
        run = await session.get(EditorialRun, run_id)
        tasks = await editorial_service.run_tasks(session, run) if run else []
        topic = await session.get(Topic, topic_id)
        brief = dict(topic.brief or {}) if topic else {}

        content = await session.scalar(
            select(Content)
            .where(
                Content.workspace_id == workspace_id,
                Content.topic_id == topic_id,
                Content.deleted_at.is_(None),
            )
            .order_by(Content.created_at.desc())
            .limit(1)
        )
        grounding: dict[str, Any] = {}
        chars = 0
        if content is not None:
            version = await session.scalar(
                select(ContentVersion).where(
                    ContentVersion.content_id == content.id,
                    ContentVersion.workspace_id == workspace_id,
                    ContentVersion.version_number == content.current_version_number,
                )
            )
            if version is not None:
                grounding = dict((version.extra_metadata or {}).get("grounding") or {})
                chars = len("".join((version.body or "").split()))

        claims = await session.scalar(
            select(func.count(Claim.id)).where(
                Claim.workspace_id == workspace_id, Claim.topic_id == topic_id
            )
        )
        spans = await session.scalar(
            select(func.count(func.distinct(ClaimEvidence.span_id)))
            .join(Claim, Claim.id == ClaimEvidence.claim_id)
            .where(Claim.workspace_id == workspace_id, Claim.topic_id == topic_id)
        )
        cost = await session.scalar(
            select(func.coalesce(func.sum(AgentRun.total_cost), 0)).where(
                AgentRun.workspace_id == workspace_id
            )
        )
        total_tokens = await session.scalar(
            select(func.coalesce(func.sum(AgentRun.total_tokens), 0)).where(
                AgentRun.workspace_id == workspace_id
            )
        )

        review = next(
            (
                task
                for task in reversed(tasks)
                if task.task_type == "review_content" and task.status == "SUCCEEDED"
            ),
            None,
        )
        output = dict(review.output or {}) if review and review.output else {}
        task_rows = [{"type": task.task_type, "status": task.status} for task in tasks]
        run_status = run.status if run else "MISSING"
        run_stage = run.stage if run else "MISSING"
        run_attempt = run.attempt if run else 0
        run_max_rounds = run.max_rounds if run else 0

    return {
        "run_id": str(run_id),
        "topic_id": str(topic_id),
        "status": run_status,
        "stage": run_stage,
        "attempt": run_attempt,
        "max_rounds": run_max_rounds,
        "verdict": output.get("verdict"),
        "score": output.get("score"),
        "issues": output.get("issues") or [],
        "thesis": brief.get("thesis"),
        "outline_count": len(brief.get("outline") or []),
        "counterpoints": len(brief.get("counterpoints") or []),
        "evidence_refs": len(brief.get("evidence_refs") or []),
        "search_degraded": bool((brief.get("search") or {}).get("degraded")),
        "chars": chars,
        "anchors": int(grounding.get("anchors") or 0),
        "bandwidth": float(grounding.get("bandwidth") or 0.0),
        "unsupported_ratio": grounding.get("unsupported_ratio"),
        "grounding_degraded": bool(grounding.get("degraded")),
        "claims": int(claims or 0),
        "spans": int(spans or 0),
        "cost": round(float(cost or 0), 4),
        "tokens": int(total_tokens or 0),
        "tasks": task_rows,
    }


async def run_one(
    meta: dict,
    expected: dict,
    *,
    workspace_id: UUID,
    user_id: UUID,
    out_dir: Path,
) -> dict[str, Any]:
    slug = meta["slug"]
    started = time.monotonic()
    topic_id = await _create_topic(workspace_id, meta)

    async with privileged_worker_session() as session:
        run, _, _ = await editorial_service.create_run(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            topic_id=topic_id,
            content_id=None,
            content_type=str(meta.get("content_type") or "ARTICLE"),
        )
        run_id = run.id

    status = await _drive(run_id, workspace_id=workspace_id, user_id=user_id)
    summary = await _collect(workspace_id=workspace_id, topic_id=topic_id, run_id=run_id)
    summary.update(
        {
            "slug": slug,
            "title": meta["title"],
            "drive_status": status,
            "must_cite_min": expected["must_cite_min"],
            "must_cite_ok": summary["anchors"] >= expected["must_cite_min"],
            "duration_s": round(time.monotonic() - started, 1),
        }
    )

    folder = out_dir / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="跑金标并留下指标")
    parser.add_argument("--only", default="", help="逗号分隔的 slug")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out-dir", default="")
    args = parser.parse_args(argv)

    if settings.llm_provider == "stub" or settings.search_provider == "stub":
        print(
            "拒绝执行：LLM_PROVIDER / SEARCH_PROVIDER 仍是 stub。"
            "假模型或假检索跑出的指标没有校准价值。",
            file=sys.stderr,
        )
        return 2

    only = {item.strip() for item in args.only.split(",") if item.strip()} or None
    items = load_golden(only, args.limit)
    if not items:
        print("没有匹配的金标选题。", file=sys.stderr)
        return 2

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.out_dir) if args.out_dir else RUNS / stamp
    out_dir.mkdir(parents=True, exist_ok=True)

    workspace_id, user_id = await _bootstrap()
    print(
        f"workspace={workspace_id} out={out_dir} topics={len(items)} "
        f"llm={settings.llm_provider} search={settings.search_provider}",
        flush=True,
    )

    summaries: list[dict[str, Any]] = []
    for index, (meta, expected) in enumerate(items, start=1):
        print(f"[{index}/{len(items)}] {meta['slug']} …", flush=True)
        try:
            summary = await run_one(
                meta,
                expected,
                workspace_id=workspace_id,
                user_id=user_id,
                out_dir=out_dir,
            )
        except Exception as exc:  # noqa: BLE001 —— 一篇失败不该终止整批
            summary = {"slug": meta["slug"], "error": f"{type(exc).__name__}: {exc}"}
            folder = out_dir / meta["slug"]
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "summary.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        summaries.append(summary)
        print(
            f"    {summary.get('drive_status') or 'ERROR'} "
            f"anchors={summary.get('anchors')} "
            f"bandwidth={summary.get('bandwidth')} "
            f"cost={summary.get('cost')}",
            flush=True,
        )

    index_payload = {
        "started_at": stamp,
        "workspace_id": str(workspace_id),
        "llm_provider": settings.llm_provider,
        "search_provider": settings.search_provider,
        "count": len(summaries),
        "summaries": summaries,
    }
    (out_dir / "index.json").write_text(
        json.dumps(index_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"done: {out_dir}")
    return 0


if __name__ == "__main__":

    async def _amain() -> int:
        try:
            return await main()
        finally:
            await dispose()

    raise SystemExit(asyncio.run(_amain()))

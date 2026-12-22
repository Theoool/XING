"""回填 external_events 全文（P3-1）。

只处理「有 URL 且还没抓过」的事件，按发现时间倒序，默认近 90 天、最多 200 条。
抓取失败会写入 fetch_status（BLOCKED / PAYWALL / NO_TEXT / ERROR），
下次不会再试 —— 除非显式把它改回 SUMMARY_ONLY。

用法::

    .venv/Scripts/python.exe scripts/db/backfill_event_full_text.py --days 90 --limit 200
    .venv/Scripts/python.exe scripts/db/backfill_event_full_text.py --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from xing.db.worker import privileged_worker_session
from xing.models.event import ExternalEvent
from xing.retrieval.fetch import content_hash, fetch_full_text
from xing.worker.fetcher import _relocate_spans


async def backfill(*, days: int, limit: int, dry_run: bool) -> dict[str, int]:
    cutoff = datetime.now(UTC) - timedelta(days=days)
    async with privileged_worker_session() as session:
        rows = list(
            (
                await session.execute(
                    select(ExternalEvent.id, ExternalEvent.url, ExternalEvent.workspace_id)
                    .where(
                        ExternalEvent.url.is_not(None),
                        ExternalEvent.fetch_status == "SUMMARY_ONLY",
                        ExternalEvent.discovered_at >= cutoff,
                    )
                    .order_by(ExternalEvent.discovered_at.desc())
                    .limit(limit)
                )
            ).all()
        )

    stats = {"candidates": len(rows), "full": 0, "skipped": 0}
    if dry_run:
        return stats

    for event_id, url, workspace_id in rows:
        result = await fetch_full_text(url or "")
        async with privileged_worker_session() as session:
            event = await session.get(ExternalEvent, event_id)
            if event is None:
                continue
            event.fetch_status = result.status
            event.fetched_at = datetime.now(UTC)
            event.full_text = result.text
            event.content_hash = content_hash(result.text) if result.text else None
            if result.text:
                await _relocate_spans(session, workspace_id, event_id, result.text)
            await session.commit()
        stats["full" if result.text else "skipped"] += 1
    return stats


async def main() -> None:
    parser = argparse.ArgumentParser(description="回填 external_events 全文")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    stats = await backfill(days=args.days, limit=args.limit, dry_run=args.dry_run)
    print(stats)


if __name__ == "__main__":
    asyncio.run(main())

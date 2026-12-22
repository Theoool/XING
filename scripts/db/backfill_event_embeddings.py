"""回填 ``external_events.embedding``：给已入库但还没有向量的事件补算。

入库路径（``event_service.ingest`` / ``rss_service.bulk_upsert_events``）已经会为新
事件写向量，但两类历史数据需要这里补：

1. 0086 迁移之前入库的事件；
2. 当时模型连接不可用/调用失败而留空的事件。

按工作区解析嵌入连接（``event_embedding`` 内部），按批更新；某条失败不会中断，
下次再跑会自然捡起仍为 NULL 的行（幂等）。

用法（仓库根目录，宿主机 .venv 或容器内）：

    python scripts/db/backfill_event_embeddings.py --hours 168
    python scripts/db/backfill_event_embeddings.py --workspace <uuid> --limit 2000
    python scripts/db/backfill_event_embeddings.py --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from xing.core.config import settings
from xing.db.worker import privileged_worker_session, dispose
from xing.models.event import LEAD_SOURCE_TYPES, ExternalEvent
from xing.services import event_embedding


async def backfill(
    *, hours: int, limit: int, workspace: UUID | None, dry_run: bool
) -> int:
    cutoff = datetime.now(UTC) - timedelta(hours=hours)
    stmt = (
        select(
            ExternalEvent.id,
            ExternalEvent.workspace_id,
            ExternalEvent.title,
            ExternalEvent.summary,
        )
        .where(
            ExternalEvent.embedding.is_(None),
            ExternalEvent.source_type.in_(LEAD_SOURCE_TYPES),
            ExternalEvent.discovered_at >= cutoff,
        )
        .order_by(ExternalEvent.discovered_at.desc())
        .limit(limit)
    )
    if workspace is not None:
        stmt = stmt.where(ExternalEvent.workspace_id == workspace)

    async with privileged_worker_session() as session:
        rows = (await session.execute(stmt)).all()

    by_workspace: dict[UUID, list[tuple[UUID, str, str | None]]] = defaultdict(list)
    for event_id, workspace_id, title, summary in rows:
        by_workspace[workspace_id].append((event_id, title, summary))

    print(
        f"pending={len(rows)} workspaces={len(by_workspace)} "
        f"embedding_model={settings.embedding_model} dry_run={dry_run}"
    )
    if dry_run or not rows:
        return 0

    written = 0
    batch = max(1, settings.embedding_batch)
    for workspace_id, items in by_workspace.items():
        async with privileged_worker_session() as session:
            for start in range(0, len(items), batch):
                count = await event_embedding.embed_rows(
                    session,
                    workspace_id=workspace_id,
                    rows=items[start : start + batch],
                )
                written += count
                await session.commit()
        print(f"workspace={workspace_id} written={written}/{len(items)}")
    print(f"done: written={written}/{len(rows)}")
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description="回填事件的语义向量")
    parser.add_argument("--hours", type=int, default=168)
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--workspace", type=UUID, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    async def _amain() -> int:
        try:
            await backfill(
                hours=args.hours,
                limit=args.limit,
                workspace=args.workspace,
                dry_run=args.dry_run,
            )
            return 0
        finally:
            await dispose()

    return asyncio.run(_amain())


if __name__ == "__main__":
    raise SystemExit(main())

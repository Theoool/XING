"""按需抓全文的 worker 任务。

它不在写作链的关键路径上：deepen 先把证据挂好（用检索片段），这条任务
随后补齐原文并把已有 span 升级成 FULLTEXT。抓不到不影响已经写好的稿子，
但 ``fetch_status`` 会让「这条引用只有摘要级依据」可被查询。
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import structlog
from sqlalchemy import select, update

from xing.content.provenance import WINDOW_CHARS, locate
from xing.db.worker import WorkerSession
from xing.models.event import ExternalEvent
from xing.models.evidence import EvidenceSpan
from xing.retrieval.fetch import content_hash, fetch_full_text
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

AGENT_NAME = "fetcher"


@handler("fetch_event_text")
async def fetch_event_text(task: TaskContext) -> dict[str, object]:
    raw_ids = task.input.get("event_ids") or []
    event_ids: list[UUID] = []
    for item in raw_ids:
        try:
            event_ids.append(UUID(str(item)))
        except (TypeError, ValueError):
            continue
    if not event_ids:
        return {"fetched": 0, "skipped": 0}

    fetched = 0
    skipped = 0
    for event_id in event_ids:
        async with WorkerSession() as session:
            row = (
                await session.execute(
                    select(
                        ExternalEvent.url,
                        ExternalEvent.fetch_status,
                        ExternalEvent.full_text,
                    ).where(
                        ExternalEvent.id == event_id,
                        ExternalEvent.workspace_id == task.workspace_id,
                    )
                )
            ).first()
        if row is None or not row.url:
            skipped += 1
            continue
        # 已抓过的不重复付费/打扰对方站点。ERROR 允许重试一次（网络抖动）。
        if row.fetch_status in {"FULL", "TOO_LARGE", "PAYWALL", "BLOCKED", "NO_TEXT"}:
            skipped += 1
            continue

        result = await fetch_full_text(row.url)
        async with WorkerSession() as session:
            await session.execute(
                update(ExternalEvent)
                .where(
                    ExternalEvent.id == event_id,
                    ExternalEvent.workspace_id == task.workspace_id,
                )
                .values(
                    full_text=result.text,
                    content_hash=content_hash(result.text) if result.text else None,
                    fetched_at=datetime.now(UTC),
                    fetch_status=result.status,
                )
            )
            if result.text:
                await _relocate_spans(session, task.workspace_id, event_id, result.text)
            await session.commit()

        if result.text:
            fetched += 1
        else:
            skipped += 1
        log.info(
            "fetcher.done",
            event_id=str(event_id),
            status=result.status,
            chars=len(result.text or ""),
        )

    return {"fetched": fetched, "skipped": skipped}


async def _relocate_spans(
    session, workspace_id: UUID, event_id: UUID, full_text: str
) -> None:
    """把已经落库的 quote 重新钉到全文上。

    引用先在摘要里定位（deepen 那一刻只有摘要），全文到位后升级为
    ``origin=FULLTEXT`` —— 这是「引文准确」从「摘要级」变成「原文级」的那一步。
    """
    spans = list(
        (
            await session.execute(
                select(EvidenceSpan).where(
                    EvidenceSpan.workspace_id == workspace_id,
                    EvidenceSpan.event_id == event_id,
                )
            )
        )
        .scalars()
        .all()
    )
    for span in spans:
        located = locate(full_text, span.quote)
        if located is None:
            continue
        start, end = located
        span.start_offset = start
        span.end_offset = end
        span.quote = full_text[start:end]
        span.window_text = full_text[max(0, start - WINDOW_CHARS) : end + WINDOW_CHARS]
        span.origin = "FULLTEXT"
        span.verified = True


__all__ = ["AGENT_NAME", "fetch_event_text"]

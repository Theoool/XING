"""Activity ledger service.

``record`` never commits unless asked: API callers write the event inside the
same transaction as the business change. Worker terminal-state hooks commit
explicitly because they run after the queue has already committed.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.activity import ActivityEvent
from xing.models.content import Approval
from xing.models.task import Task, TaskStatus
from xing.schemas.activity import ActivityOut, OpenApprovalOut, OpenTaskOut, TodayOut

_HIGH_SIGNAL_TASK_PREFIXES = (
    "write",
    "draft",
    "article",
    "creative",
    "variant",
    "content",
    "plan",
    "opinion",
)

_NOISY_TASK_PREFIXES = ("digest", "memory", "rss", "reindex", "embed")


def task_importance(task_type: str, *, failed: bool = False) -> int:
    """Heuristic importance for task terminal events.

    Failures matter more than successes: a failed writing task is something the
    user must see in tomorrow's digest, while a successful RSS poll is noise.
    """
    base = 2
    if task_type.startswith(_HIGH_SIGNAL_TASK_PREFIXES):
        base = 3
    elif task_type.startswith(_NOISY_TASK_PREFIXES):
        base = 1
    if failed:
        base = min(5, base + 2)
    return base


async def record(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    actor_id: UUID | None,
    source: str,
    event_type: str,
    importance: int,
    entity_type: str | None = None,
    entity_id: UUID | None = None,
    task_id: UUID | None = None,
    agent_run_id: UUID | None = None,
    payload: dict[str, Any] | None = None,
    dedupe_key: str | None = None,
    occurred_at: datetime | None = None,
    commit: bool = False,
) -> UUID:
    """Append one event. Idempotent on ``(workspace_id, dedupe_key)``."""
    if not 1 <= importance <= 5:
        raise ValueError("importance must be between 1 and 5")

    if dedupe_key is None:
        entity_key = str(entity_id) if entity_id is not None else uuid4().hex
        dedupe_key = f"{source}:{event_type}:{entity_type}:{entity_key}"

    stmt = (
        pg_insert(ActivityEvent)
        .values(
            workspace_id=workspace_id,
            actor_id=actor_id,
            source=source,
            event_type=event_type,
            importance=importance,
            occurred_at=occurred_at or datetime.now(UTC),
            entity_type=entity_type,
            entity_id=entity_id,
            task_id=task_id,
            agent_run_id=agent_run_id,
            payload=payload or {},
            dedupe_key=dedupe_key,
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "dedupe_key"])
        .returning(ActivityEvent.id)
    )
    inserted = await session.scalar(stmt)
    if inserted is None:
        inserted = await session.scalar(
            select(ActivityEvent.id).where(
                ActivityEvent.workspace_id == workspace_id,
                ActivityEvent.dedupe_key == dedupe_key,
            )
        )
    if commit:
        await session.commit()
    else:
        await session.flush()
    assert inserted is not None
    return inserted


async def timeline(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    sources: list[str] | None = None,
    min_importance: int = 1,
    limit: int = 100,
) -> list[ActivityOut]:
    stmt = select(ActivityEvent).where(ActivityEvent.workspace_id == workspace_id)
    if user_id is not None:
        stmt = stmt.where(ActivityEvent.actor_id == user_id)
    if start is not None:
        stmt = stmt.where(ActivityEvent.occurred_at >= start)
    if end is not None:
        stmt = stmt.where(ActivityEvent.occurred_at < end)
    if sources:
        stmt = stmt.where(ActivityEvent.source.in_(sources))
    stmt = stmt.where(ActivityEvent.importance >= min_importance)
    stmt = stmt.order_by(ActivityEvent.occurred_at.desc(), ActivityEvent.id.desc())
    stmt = stmt.limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [ActivityOut.model_validate(row) for row in rows]


def day_bounds(day: date, tz_name: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(tz_name)
    start = datetime.combine(day, time.min, tzinfo=tz)
    return start, start + timedelta(days=1)


async def today(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    tz_name: str = "Asia/Shanghai",
    day: date | None = None,
) -> TodayOut:
    tz = ZoneInfo(tz_name)
    target = day or datetime.now(tz).date()
    start, end = day_bounds(target, tz_name)

    by_source_rows = (
        await session.execute(
            select(ActivityEvent.source, func.count())
            .where(
                ActivityEvent.workspace_id == workspace_id,
                ActivityEvent.actor_id == user_id,
                ActivityEvent.occurred_at >= start,
                ActivityEvent.occurred_at < end,
            )
            .group_by(ActivityEvent.source)
        )
    ).all()
    by_source = {str(source): int(count) for source, count in by_source_rows}

    highlights = (
        (
            await session.execute(
                select(ActivityEvent)
                .where(
                    ActivityEvent.workspace_id == workspace_id,
                    ActivityEvent.actor_id == user_id,
                    ActivityEvent.occurred_at >= start,
                    ActivityEvent.occurred_at < end,
                    ActivityEvent.importance >= 3,
                )
                .order_by(ActivityEvent.occurred_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )

    open_task_rows = (
        (
            await session.execute(
                select(Task)
                .where(
                    Task.workspace_id == workspace_id,
                    Task.status.in_(
                        [TaskStatus.READY, TaskStatus.RUNNING, TaskStatus.FAILED]
                    ),
                    Task.updated_at >= start,
                )
                .order_by(Task.updated_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )

    approval_rows = (
        (
            await session.execute(
                select(Approval)
                .where(
                    Approval.workspace_id == workspace_id,
                    Approval.status == "PENDING",
                )
                .order_by(Approval.created_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )

    return TodayOut(
        day=target,
        timezone=tz_name,
        event_count=sum(by_source.values()),
        by_source=by_source,
        highlights=[ActivityOut.model_validate(row) for row in highlights],
        open_tasks=[
            OpenTaskOut(
                id=row.id,
                task_type=row.task_type,
                status=row.status,
                created_at=row.created_at,
                error=row.error,
            )
            for row in open_task_rows
        ],
        pending_approvals=[
            OpenApprovalOut(
                id=row.id,
                content_id=row.content_id,
                stage=row.stage,
                created_at=row.created_at,
            )
            for row in approval_rows
        ],
    )


__all__ = ["day_bounds", "record", "timeline", "today"]

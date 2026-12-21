"""Daily digest builder and dispatcher.

Highlights are always derived from ``activity_events``; the model only writes
the narrative summary. That keeps every highlight clickable and prevents a
hallucinated event id from entering the digest.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.llm import task_runtime as runtime
from xing.models.activity import ActivityEvent
from xing.models.content import Approval
from xing.models.digest import DailyDigest
from xing.models.runtime import LlmPurpose
from xing.models.task import Task, TaskStatus
from xing.schemas.digest import DigestHighlightOut, DigestOut
from xing.schemas.task import TaskCreate
from xing.services import activity_service, task_service

log = structlog.get_logger(__name__)

MAX_EVENTS = 200


class DigestDraft(BaseModel):
    summary_md: str
    open_loops: list[str] = []


_DIGEST_SHAPE = {"summary_md": "str", "open_loops": ["str"]}


def _event_line(event: ActivityEvent) -> str:
    payload = event.payload or {}
    detail = payload.get("task_type") or payload.get("title") or payload.get("decision_type")
    suffix = f"（{detail}）" if detail else ""
    return f"- {event.event_type}{suffix}"


def _deterministic_summary(events: list[ActivityEvent], digest_day: date) -> str:
    if not events:
        return f"{digest_day.isoformat()} 没有记录到活动。"
    counts: dict[str, int] = {}
    for event in events:
        counts[event.event_type] = counts.get(event.event_type, 0) + 1
    parts = [f"{key} × {value}" for key, value in sorted(counts.items())]
    return f"{digest_day.isoformat()} 共 {len(events)} 条活动：" + "；".join(parts) + "。"


async def _llm_summary(
    *, workspace_id: UUID, user_id: UUID, digest_day: date, events: list[ActivityEvent]
) -> str | None:
    if settings.llm_provider == "stub":
        return None
    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=workspace_id,
            agent_name="daily_digest",
            goal=f"生成 {digest_day.isoformat()} 的工作摘要",
            max_steps=1,
            max_cost=Decimal("0.2"),
        )
    )
    try:
        lines = "\n".join(_event_line(event) for event in events)
        draft = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.ANALYZE,
            step_no=0,
            system=(
                "你是工作摘要助手。只根据给定活动写 3-6 句中文摘要，"
                "不要编造活动，不要评价，不要输出 Markdown 标题。"
            ),
            prompt=(
                f"活动：\n{lines}\n\n"
                "请总结今天完成了什么、有什么未完成。\n"
                '只输出一个 JSON 对象：{"summary_md": "中文摘要", "open_loops": ["未完成项"]}'
            ),
            schema=DigestDraft,
            shape=_DIGEST_SHAPE,
            max_output_tokens=600,
        )
        await runtime.finish_run(run_id, output={"events": len(events)})
        return draft.summary_md.strip() or None
    except Exception:
        log.warning("digest.llm_summary_failed", exc_info=True)
        await runtime.close_run_safely(run_id, RuntimeError("digest summary failed"))
        return None


async def summary_input(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    day: date,
    tz_name: str | None = None,
) -> list[str]:
    """返回当天摘要输入的事件行；LangGraph handler 与 build_for_user 共用同一口径。"""
    tz = tz_name or settings.digest_timezone
    start, end = activity_service.day_bounds(day, tz)
    events = (
        (
            await session.execute(
                select(ActivityEvent)
                .where(
                    ActivityEvent.workspace_id == workspace_id,
                    ActivityEvent.actor_id == user_id,
                    ActivityEvent.occurred_at >= start,
                    ActivityEvent.occurred_at < end,
                    ActivityEvent.importance >= 2,
                )
                .order_by(ActivityEvent.occurred_at.asc())
                .limit(MAX_EVENTS)
            )
        )
        .scalars()
        .all()
    )
    return [_event_line(event) for event in events]


async def build_for_user(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    day: date,
    tz_name: str | None = None,
    summary_override: str | None = None,
    open_loops_override: list[str] | None = None,
) -> DigestOut:
    tz_name = tz_name or settings.digest_timezone
    start, end = activity_service.day_bounds(day, tz_name)

    events = list(
        (
            await session.execute(
                select(ActivityEvent)
                .where(
                    ActivityEvent.workspace_id == workspace_id,
                    ActivityEvent.actor_id == user_id,
                    ActivityEvent.occurred_at >= start,
                    ActivityEvent.occurred_at < end,
                    ActivityEvent.importance >= 2,
                )
                .order_by(ActivityEvent.occurred_at.asc())
                .limit(MAX_EVENTS)
            )
        )
        .scalars()
        .all()
    )

    top = sorted(events, key=lambda event: (-event.importance, event.occurred_at))[:12]
    highlights = [
        DigestHighlightOut(
            event_id=event.id,
            source=event.source,
            importance=event.importance,
            text=_event_line(event).removeprefix("- "),
        )
        for event in top
    ]

    open_task_rows = (
        (
            await session.execute(
                select(Task)
                .where(
                    Task.workspace_id == workspace_id,
                    Task.created_by == user_id,
                    Task.status.in_([TaskStatus.READY, TaskStatus.RUNNING, TaskStatus.FAILED]),
                    Task.updated_at >= start,
                    Task.updated_at < end,
                )
                .order_by(Task.updated_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    open_loops = [f"{row.task_type} 仍处于 {row.status}" for row in open_task_rows]

    pending_approvals = await session.scalar(
        select(func.count())
        .select_from(Approval)
        .where(Approval.workspace_id == workspace_id, Approval.status == "PENDING")
    )
    if pending_approvals:
        open_loops.append(f"有 {pending_approvals} 条内容待审批")

    if open_loops_override:
        for item in open_loops_override:
            if item and item not in open_loops:
                open_loops.append(item)

    summary = summary_override or await _llm_summary(
        workspace_id=workspace_id, user_id=user_id, digest_day=day, events=events
    )
    if not summary:
        summary = _deterministic_summary(events, day)

    payload: dict[str, Any] = {
        "period": "DAY",
        "summary_md": summary,
        "highlights": [item.model_dump(mode="json") for item in highlights],
        "open_loops": open_loops,
        "event_count": len(events),
        "first_event_id": events[0].id if events else None,
        "last_event_id": events[-1].id if events else None,
        "model": settings.llm_model if settings.llm_provider != "stub" else "stub",
        "status": "READY",
    }
    stmt = (
        pg_insert(DailyDigest)
        .values(
            workspace_id=workspace_id,
            user_id=user_id,
            digest_date=day,
            timezone=tz_name,
            **payload,
        )
        .on_conflict_do_update(
            index_elements=["workspace_id", "user_id", "digest_date", "period"],
            set_=payload,
        )
        .returning(DailyDigest.id)
    )
    digest_id = await session.scalar(stmt)
    await session.commit()
    row = await session.get(DailyDigest, digest_id)
    assert row is not None
    return DigestOut.model_validate(row)


async def list_digests(
    session: AsyncSession, *, workspace_id: UUID, user_id: UUID, limit: int = 30
) -> list[DigestOut]:
    rows = (
        (
            await session.execute(
                select(DailyDigest)
                .where(
                    DailyDigest.workspace_id == workspace_id,
                    DailyDigest.user_id == user_id,
                )
                .order_by(DailyDigest.digest_date.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [DigestOut.model_validate(row) for row in rows]


async def get_digest(
    session: AsyncSession, *, workspace_id: UUID, user_id: UUID, day: date
) -> DigestOut | None:
    row = (
        await session.execute(
            select(DailyDigest).where(
                DailyDigest.workspace_id == workspace_id,
                DailyDigest.user_id == user_id,
                DailyDigest.digest_date == day,
                DailyDigest.period == "DAY",
            )
        )
    ).scalar_one_or_none()
    return DigestOut.model_validate(row) if row is not None else None


async def enqueue_due(
    session: AsyncSession, *, now: datetime | None = None, limit: int = 50
) -> int:
    """Enqueue yesterday's digest for every (workspace, user) with events."""
    tz = ZoneInfo(settings.digest_timezone)
    current = now or datetime.now(UTC)
    local_day = current.astimezone(tz).date()
    yesterday = local_day - timedelta(days=1)
    start, end = activity_service.day_bounds(yesterday, settings.digest_timezone)

    pairs = (
        await session.execute(
            select(ActivityEvent.workspace_id, ActivityEvent.actor_id)
            .where(
                ActivityEvent.occurred_at >= start,
                ActivityEvent.occurred_at < end,
                ActivityEvent.actor_id.is_not(None),
                ActivityEvent.importance >= 2,
            )
            .group_by(ActivityEvent.workspace_id, ActivityEvent.actor_id)
            .limit(limit)
        )
    ).all()

    enqueued = 0
    for workspace_id, user_id in pairs:
        existing = await session.scalar(
            select(DailyDigest.id).where(
                DailyDigest.workspace_id == workspace_id,
                DailyDigest.user_id == user_id,
                DailyDigest.digest_date == yesterday,
                DailyDigest.period == "DAY",
            )
        )
        if existing is not None:
            continue
        await task_service.create_task(
            session,
            workspace_id=workspace_id,
            payload=TaskCreate(
                task_type="build_daily_digest",
                input={
                    "user_id": str(user_id),
                    "day": yesterday.isoformat(),
                    "timezone": settings.digest_timezone,
                },
                dedup_key=f"digest:{workspace_id}:{user_id}:{yesterday.isoformat()}",
            ),
            created_by=user_id,
            action_kind="build_digest",
        )
        enqueued += 1
    return enqueued


__all__ = [
    "DigestDraft",
    "build_for_user",
    "summary_input",
    "enqueue_due",
    "get_digest",
    "list_digests",
]

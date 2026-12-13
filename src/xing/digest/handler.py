"""Worker entry point for a per-user daily digest."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.services import digest_service, memory_service, retro_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler


@handler("build_daily_digest")
async def build_daily_digest(task: TaskContext) -> dict[str, Any]:
    raw_user = task.input.get("user_id")
    raw_day = task.input.get("day")
    if not raw_user or not raw_day:
        raise NonRetryableError("缺少 user_id 或 day", code="INVALID_INPUT")
    try:
        user_id = UUID(str(raw_user))
        day = date.fromisoformat(str(raw_day))
    except ValueError as exc:
        raise NonRetryableError(f"非法输入: {exc}", code="INVALID_INPUT") from exc

    async with WorkerSession() as session:
        digest = await digest_service.build_for_user(
            session,
            workspace_id=task.workspace_id,
            user_id=user_id,
            day=day,
            tz_name=str(task.input.get("timezone") or "Asia/Shanghai"),
        )
    async with WorkerSession() as session:
        await memory_service.enqueue_extraction(
            session,
            workspace_id=task.workspace_id,
            user_id=user_id,
            day=day,
            tz_name=str(task.input.get("timezone") or "Asia/Shanghai"),
        )
    return {
        "digest_id": str(digest.id),
        "day": digest.digest_date.isoformat(),
        "event_count": digest.event_count,
    }

@handler("weekly_review")
async def weekly_review(task: TaskContext) -> dict[str, Any]:
    raw_user = task.input.get("user_id") or task.created_by
    if not raw_user:
        raise NonRetryableError("周复盘需要 user_id 或任务发起人", code="INVALID_INPUT")
    raw_week = task.input.get("week_start")
    try:
        week_start = date.fromisoformat(str(raw_week)) if raw_week else None
    except ValueError as exc:
        raise NonRetryableError(f"非法 week_start: {raw_week}", code="INVALID_INPUT") from exc

    async with WorkerSession() as session:
        digest = await retro_service.build_weekly_review(
            session,
            workspace_id=task.workspace_id,
            user_id=UUID(str(raw_user)),
            week_start=week_start,
            tz_name=str(task.input.get("timezone") or "Asia/Shanghai"),
        )
    return {
        "digest_id": str(digest.id),
        "week_start": digest.digest_date.isoformat(),
        "period": digest.period,
        "publications": digest.event_count,
    }

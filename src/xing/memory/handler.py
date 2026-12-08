"""Worker entry point for memory extraction."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.services import memory_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler


@handler("extract_memories")
async def extract_memories(task: TaskContext) -> dict[str, Any]:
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
        written = await memory_service.extract_from_events(
            session,
            workspace_id=task.workspace_id,
            user_id=user_id,
            day=day,
            tz_name=str(task.input.get("timezone") or "Asia/Shanghai"),
        )
    return {"written": written, "day": day.isoformat()}

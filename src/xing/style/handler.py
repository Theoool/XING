"""风格反馈的确定性 worker handler（``capture_style_feedback``）。

它不调模型：把两版正文的差异分类成一条反馈事件（``voice_service.record_feedback``），
**不改档案**（档案只在 ``derive_voice`` 里重算）。原属 ``agents/voice.py``，G1 清空
``agents/`` 时搬到风格域——它本来就是确定性的领域逻辑，不是 Agent。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.models.content import ContentVersion
from xing.services import voice_service
from xing.style import diff as style_diff
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)


@handler("capture_style_feedback")
async def capture_style_feedback(task: TaskContext) -> dict[str, Any]:
    """两版之间的差异 → 反馈事件。**不改档案**。"""
    content_id = _uuid(task.input.get("content_id"))
    base = _int(task.input.get("base_version"))
    new = _int(task.input.get("new_version"))
    if content_id is None or base is None or new is None:
        raise NonRetryableError(
            "capture_style_feedback 需要 content_id / base_version / new_version",
            code="MISSING_INPUT",
        )

    pair = await _bodies(task, content_id=content_id, base=base, new=new)
    if pair is None:
        # 用户改完又删了正文：学习是机会性的，不该把任务判成失败。
        return {"recorded": False, "reason": "版本已不存在（可能已删除）"}
    before, after = pair
    signal = style_diff.classify(before, after)
    if signal is None:
        return {"recorded": False, "reason": "两版正文相同"}

    async with WorkerSession() as session:
        event = await voice_service.record_feedback(
            session,
            workspace_id=task.workspace_id,
            signal=signal,
            origin=str(task.input.get("origin") or "USER_REVISION"),
            content_id=content_id,
        )
        await session.commit()
        event_id = event.id

    log.info(
        "voice.feedback_captured",
        content_id=str(content_id),
        edit_type=signal.edit_type,
        signal=signal.signal,
        confidence=signal.confidence,
    )
    return {
        "recorded": True,
        "event_id": str(event_id),
        "edit_type": signal.edit_type,
        "signal": signal.signal,
        "learnable": signal.learnable,
    }


async def _bodies(
    task: TaskContext, *, content_id: UUID, base: int, new: int
) -> tuple[str, str] | None:
    async with WorkerSession() as session:
        rows = (
            await session.execute(
                select(ContentVersion.version_number, ContentVersion.body).where(
                    ContentVersion.content_id == content_id,
                    ContentVersion.workspace_id == task.workspace_id,
                    ContentVersion.version_number.in_((base, new)),
                )
            )
        ).all()
    by_version = {int(number): body or "" for number, body in rows}
    if base not in by_version or new not in by_version:
        return None
    return by_version[base], by_version[new]


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


__all__ = ["capture_style_feedback"]

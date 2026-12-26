"""作者档案自动重算的 best-effort 入口：失败只记 warning，不挡主流程。

导入 / 定稿 / 审批通过后都要「顺手」重算一次风格档案，三处结构相同：
``voice_service.enqueue_rebuild(source="auto")``，失败只记一条告警。
放在独立小模块而不是 ``voice_service.py``：后者已在体积 ratchet 预算上，
且这三处调用方不需要知道 ``source="auto"`` 与告警字段的细节。
"""

from __future__ import annotations

from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from xing.services import voice_service

log = structlog.get_logger(__name__)


async def enqueue_rebuild_best_effort(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    created_by: UUID,
    content_id: UUID,
    log_event: str,
) -> None:
    """排一次自动重算；失败只记 ``log_event`` 告警，不抛给调用方。

    ``log_event`` 由调用方给（资产侧与正文侧的事件名不同），
    其余与 ``voice_service.enqueue_rebuild(source="auto")`` 完全一致。
    """
    try:
        await voice_service.enqueue_rebuild(
            session,
            workspace_id=workspace_id,
            created_by=created_by,
            source="auto",
        )
    except Exception as exc:  # noqa: BLE001 —— 学习是附带的
        log.warning(
            log_event,
            workspace_id=str(workspace_id),
            content_id=str(content_id),
            error=str(exc)[:200],
        )


__all__ = ["enqueue_rebuild_best_effort"]

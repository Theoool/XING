"""编辑流程的自动推进与丢失回调补偿。

从 ``editorial_service`` 拆出：按 RUNNING run 扫描、批量核对 SUCCEEDED 任务再推进。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.models.editorial import EditorialRun, EditorialRunStatus
from xing.models.task import Task

log = structlog.get_logger(__name__)


async def auto_advance(run_id: UUID, *, worker_session: Callable[..., Any]) -> bool:
    """任务成功后的自动推进。只动 RUNNING 的 run，其他状态一律不碰。

    由 worker 在任务收尾之后调用，所以它自己开一个 WorkerSession，不能复用
    执行任务的连接 —— 那条连接上刚刚 finalize 过，状态是否可见不该赌。

    返回是否真的推进了。调用方**不能**因为这个返回 False 就把任务判失败：
    自动推进是旁路，不是任务的一部分。
    """
    from xing.services import editorial_service

    async with worker_session() as session:
        run = await session.get(EditorialRun, run_id)
        if run is None or run.status != EditorialRunStatus.RUNNING:
            return False
        await editorial_service.advance(
            session,
            workspace_id=run.workspace_id,
            user_id=run.created_by,
            run_id=run.id,
        )
        return True


async def recover_completed_stages(
    *, limit: int = 20, worker_session: Callable[..., Any]
) -> int:
    """补偿「任务已成功、但自动推进没发生」的 RUNNING 流程。

    自动推进原本只在任务成功回调里触发；worker 滚动重启、进程被杀或一次瞬时
    异常都可能让回调丢失。补偿查询先只取少量 RUNNING 流程，再把其中的 UUID
    批量查 tasks 主键，避免把整个 tasks 表按文本 Join；正常路径最多两次索引查询。
    """
    from xing.services import editorial_service

    async with worker_session() as session:
        rows = (
            await session.execute(
                select(EditorialRun.id, EditorialRun.state)
                .where(
                    EditorialRun.status == EditorialRunStatus.RUNNING,
                    EditorialRun.state["last_task_id"].astext.is_not(None),
                )
                .order_by(EditorialRun.updated_at.asc())
                .limit(max(1, limit) * 10)
            )
        ).all()
        if not rows:
            return 0

        wanted: list[tuple[UUID, UUID]] = []
        for run_id, state in rows:
            try:
                task_id = UUID(str((state or {}).get("last_task_id") or ""))
            except (TypeError, ValueError):
                continue
            wanted.append((run_id, task_id))
        if not wanted:
            return 0

        succeeded = set(
            (
                await session.execute(
                    select(Task.id).where(
                        Task.id.in_([task_id for _, task_id in wanted]),
                        Task.status == "SUCCEEDED",
                    )
                )
            )
            .scalars()
            .all()
        )

    run_ids = [run_id for run_id, task_id in wanted if task_id in succeeded][: max(1, limit)]
    recovered = 0
    for run_id in run_ids:
        try:
            if await editorial_service.auto_advance(run_id):
                recovered += 1
                log.info("editorial.completed_stage_recovered", run_id=str(run_id))
        except Exception as exc:  # noqa: BLE001 - 单条补偿失败不能阻塞整个 worker
            log.warning(
                "editorial.completed_stage_recovery_failed",
                run_id=str(run_id),
                error=str(exc)[:300],
            )
    return recovered



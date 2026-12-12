"""``cluster_events`` handler：重建同题聚合。

任务不带 workspace_id 时重建所有窗口内有事件的 workspace；带则只重建一个。
聚类是确定性规则，不需要模型，失败可直接重试。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from xing.db.worker import WorkerSession
from xing.services import cluster_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler


@handler("cluster_events")
async def cluster_events(task: TaskContext) -> dict[str, Any]:
    raw_workspace = task.input.get("workspace_id")
    workspace_id = UUID(str(raw_workspace)) if raw_workspace else None
    async with WorkerSession() as session:
        if workspace_id is None:
            stats = await cluster_service.rebuild_all(session)
        else:
            stats = await cluster_service.rebuild_workspace(session, workspace_id=workspace_id)
    return stats


__all__ = ["cluster_events"]

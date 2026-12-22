"""零锚点成稿必须在活动流里可见（P0 止血项）。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.models.activity import ActivityEvent
from xing.worker.context import TaskContext
from xing.worker.graph_writer_support import _flag_grounding

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    created = await client.post(f"{API}/workspaces", json={"name": f"grounding-{uuid4()}"})
    assert created.status_code == 201, created.text
    workspace = created.json()
    yield workspace
    # 队列是全租户共享的：不删工作区，留下的 READY 任务会被别的用例领走。
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": workspace["id"]}
        )
    await admin.dispose()


def _ctx(workspace_id: UUID) -> TaskContext:
    # 只用到 workspace_id 与 task_id，直接构造比落一行 tasks 更省。
    return TaskContext(
        id=uuid4(),
        workspace_id=workspace_id,
        task_type="write_content",
        input={},
        retry_count=0,
        max_retries=0,
    )


async def _events(workspace_id: UUID, content_id: UUID) -> list[ActivityEvent]:
    async with privileged_worker_session() as db:
        return list(
            (
                await db.execute(
                    select(ActivityEvent).where(
                        ActivityEvent.workspace_id == workspace_id,
                        ActivityEvent.event_type == "content.grounding_degraded",
                        ActivityEvent.entity_id == content_id,
                    )
                )
            )
            .scalars()
            .all()
        )


async def test_degraded_grounding_flags_activity_exactly_once(workspace: dict) -> None:
    ws = UUID(workspace["id"])
    ctx = _ctx(ws)
    content_id = uuid4()
    grounding = {
        "evidence_count": 0,
        "evidence_chars": 0,
        "anchors": 0,
        "bandwidth": 0.0,
        "degraded": True,
    }

    await _flag_grounding(
        ctx, content_id=content_id, version_number=1, grounding=grounding
    )
    # 重跑同一版不能刷出第二条：活动流是「发生了什么」，不是「跑了几次」。
    await _flag_grounding(
        ctx, content_id=content_id, version_number=1, grounding=grounding
    )

    rows = await _events(ws, content_id)
    assert len(rows) == 1
    assert rows[0].importance == 4
    assert rows[0].source == "WRITE"
    assert (rows[0].payload or {}).get("anchors") == 0


async def test_grounded_draft_does_not_flag(workspace: dict) -> None:
    ws = UUID(workspace["id"])
    content_id = uuid4()

    await _flag_grounding(
        _ctx(ws),
        content_id=content_id,
        version_number=1,
        grounding={
            "evidence_count": 4,
            "evidence_chars": 640,
            "anchors": 6,
            "bandwidth": 0.3,
            "degraded": False,
        },
    )

    assert await _events(ws, content_id) == []

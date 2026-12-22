"""驳回 → 自动修订一次 → 自动复审（P0 闭环）。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.models.task import Task

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    created = await client.post(f"{API}/workspaces", json={"name": f"revise-{uuid4()}"})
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


async def _content(client: AsyncClient, workspace_id: str) -> dict:
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={
            "title": "签字权的真空",
            "body": "签字不是技术判断，是把风险转嫁给流程。" * 20,
            "content_type": "ARTICLE",
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


async def _tasks(workspace_id: str) -> list[Task]:
    async with privileged_worker_session() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(
                        Task.workspace_id == UUID(workspace_id),
                        Task.task_type.in_(["rewrite_content", "review_content"]),
                    )
                    .order_by(Task.created_at)
                )
            )
            .scalars()
            .all()
        )


async def test_reject_with_reason_enqueues_one_revision_and_review(
    client: AsyncClient, workspace: dict
) -> None:
    content = await _content(client, workspace["id"])
    base = f"{API}/workspaces/{workspace['id']}/contents/{content['id']}"

    rejected = await client.post(
        base + "/reject",
        json={"comment": "开头绕了三百字还没给结论，先把判断提到第二段。"},
    )
    assert rejected.status_code == 200, rejected.text

    tasks = await _tasks(workspace["id"])
    by_type = {task.task_type: task for task in tasks}
    assert set(by_type) == {"rewrite_content", "review_content"}

    rewrite = by_type["rewrite_content"]
    assert rewrite.dedup_key == f"content:{content['id']}:auto-revise:1"
    assert rewrite.input["auto_revision"] is True
    assert rewrite.input["affected_only"] is True
    assert rewrite.input["base_version"] == 1
    assert "结论" in rewrite.input["instruction"]

    review = by_type["review_content"]
    assert review.dedup_key == f"content:{content['id']}:auto-review:1"
    assert review.depends_on == [rewrite.id]
    assert review.input["content_id"] == content["id"]

    # 第二次驳回不再新开生产線：同一对任务返回既有行。
    again = await client.post(
        base + "/reject",
        json={"comment": "还是不行，第二段和第三段在重复同一个意思。"},
    )
    assert again.status_code == 200, again.text
    assert len(await _tasks(workspace["id"])) == 2


async def test_reject_without_actionable_reason_does_not_revise(
    client: AsyncClient, workspace: dict
) -> None:
    content = await _content(client, workspace["id"])
    base = f"{API}/workspaces/{workspace['id']}/contents/{content['id']}"

    rejected = await client.post(base + "/reject", json={"comment": "不行"})
    assert rejected.status_code == 200, rejected.text
    assert await _tasks(workspace["id"]) == []

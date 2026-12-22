"""Title stage: fallback path and candidate API."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.db.session import SessionLocal, bind_rls
from xing.db.worker import privileged_worker_session
from xing.models.content import Content
from xing.models.task import Task
from xing.schemas.task import TaskCreate
from xing.schemas.titles import TitleCandidates
from xing.services import task_service
from xing.worker.context import TaskContext
from xing.worker.graph_authoring import _titles_normalize as _normalize
from xing.worker.graph_authoring import handle_generate_titles as generate_titles

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"titles-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def test_title_fallback_and_endpoint(client: AsyncClient, workspace: dict) -> None:
    identity = await ensure_dev_identity()
    assert identity is not None
    workspace_id = UUID(workspace["id"])

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents",
        json={
            "title": "为什么先做执行底座",
            "body": "这是一篇关于执行底座的文章。" * 80,
            "content_type": "ARTICLE",
        },
    )
    assert created.status_code == 201, created.text
    content_id = UUID(created.json()["id"])
    async with SessionLocal() as session:
        await bind_rls(session, user_id=identity.user_id, workspace_id=workspace_id)
        upstream = await task_service.create_task(
            session,
            workspace_id=workspace_id,
            payload=TaskCreate(task_type="echo", input={}),
            created_by=identity.user_id,
        )
        upstream_id = upstream.id
        await session.execute(
            update(Content).where(Content.id == content_id).values(source_task_id=upstream_id)
        )
        await session.commit()

    async with privileged_worker_session() as session:
        task_row = Task(
            workspace_id=workspace_id,
            task_type="generate_titles",
            input={"upstream_task_id": str(upstream_id)},
            created_by=identity.user_id,
        )
        session.add(task_row)
        await session.commit()
        ctx = TaskContext.from_task(task_row)

    output = await generate_titles(ctx)
    # 图路径在 stub 下也真跑一次（StubChatModel 合成合法候选），不再有旧 handler 的
    # 「stub 直接给原标题」捷径 —— 账本能看到这次调用。
    assert output["degraded"] is False
    assert output["titles"], "stub 模型应当合成候选"
    assert output["recommended_title"] == output["titles"][output["recommended_index"]]["title"]

    # 模拟 worker 收尾：把 handler 的返回值写进 tasks.output（GET /titles 读的是它）
    async with privileged_worker_session() as session:
        # 状态机守卫只认合法迁移：READY → RUNNING → SUCCEEDED
        await session.execute(update(Task).where(Task.id == ctx.id).values(status="RUNNING"))
        await session.execute(
            update(Task).where(Task.id == ctx.id).values(status="SUCCEEDED", output=output)
        )
        await session.commit()

    fetched = await client.get(f"{API}/workspaces/{workspace['id']}/contents/{content_id}/titles")
    assert fetched.status_code == 200, fetched.text
    body = fetched.json()
    assert body["degraded"] is False
    assert body["titles"][0]["title"] == output["titles"][0]["title"]


    chosen = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content_id}/titles/select",
        json={"title": "新的标题"},
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["title"] == "新的标题"


def test_normalize_keeps_recommended_candidate_aligned() -> None:
    result = TitleCandidates.model_validate(
        {
            "titles": [
                {"title": "第一条有效标题", "style": "OPINION", "promise": "p1"},
                {"title": "第一条有效标题", "style": "NUMBER", "promise": "重复"},
                {"title": "第二条有效标题", "style": "CONTRAST", "promise": "p2"},
                {"title": "第三条有效标题", "style": "QUESTION", "promise": "p3"},
            ],
            "recommended_index": 3,
            "summary": "",
            "cover_copy": "",
        }
    )
    titles, recommended_index = _normalize(result)
    assert [item.title for item in titles] == [
        "第一条有效标题",
        "第二条有效标题",
        "第三条有效标题",
    ]
    # 第 1 条重复被过滤后，原下标 3 应对应到新列表的第 2 条，而不是被 clamp 错位。
    assert recommended_index == 2
    assert titles[recommended_index].title == "第三条有效标题"


def test_title_schema_tolerates_blank_promise_and_bad_index() -> None:
    result = TitleCandidates.model_validate(
        {
            "titles": [{"title": "短标题", "style": "HOWTO"}],
            "recommended_index": 9,
        }
    )
    titles, recommended_index = _normalize(result)
    assert len(titles) == 1
    assert recommended_index == 0
    assert titles[0].promise == ""


async def test_generate_endpoint_enqueues_title_task(client: AsyncClient, workspace: dict) -> None:
    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents",
        json={
            "title": "手动生成标题",
            "body": "这是一篇关于执行底座的文章。" * 80,
            "content_type": "ARTICLE",
        },
    )
    assert created.status_code == 201, created.text
    content_id = created.json()["id"]

    started = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content_id}/titles/generate"
    )
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["status"] == "pending"
    assert body["task_id"]

    # 连点复用同一条在途任务，不重复排产。
    again = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content_id}/titles/generate"
    )
    assert again.status_code == 200, again.text
    assert again.json()["task_id"] == body["task_id"]

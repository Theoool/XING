"""Title stage: fallback path and candidate API."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.agents.schemas import TitleCandidates
from xing.agents.titles import _normalize, generate_titles
from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.db.session import SessionLocal, bind_rls
from xing.models.content import Content
from xing.schemas.task import TaskCreate
from xing.services import task_service
from xing.worker.context import TaskContext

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
            update(Content)
            .where(Content.id == content_id)
            .values(source_task_id=upstream_id)
        )
        await session.commit()

    ctx = TaskContext(
        id=uuid4(),
        workspace_id=workspace_id,
        task_type="generate_titles",
        input={"upstream_task_id": str(upstream_id)},
        retry_count=0,
        max_retries=3,
        created_by=identity.user_id,
    )
    output = await generate_titles(ctx)
    assert output["degraded"] is True
    assert output["titles"][0]["title"] == "为什么先做执行底座"

    fetched = await client.get(
        f"{API}/workspaces/{workspace['id']}/contents/{content_id}/titles"
    )
    assert fetched.status_code == 200, fetched.text
    body = fetched.json()
    assert body["degraded"] is True
    assert body["titles"][0]["title"] == "为什么先做执行底座"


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

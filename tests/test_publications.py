"""发布记录读取接口。

发布写接口此前只有“登记”和“录指标”，前端无法回读历史。这里覆盖新增的
两个只读端点：内容维度列发布记录、发布记录维度列时间桶快照。
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-pub-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    # 宿主机直跑时 migration_database_url 可能指向 compose 的 db 主机；
    # 连不上不应把业务断言已经通过的用例拖成 error。
    try:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
        await admin.dispose()
    except Exception:
        pass


async def _create_content(client: AsyncClient, workspace_id: str) -> str:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": "发布测试稿", "content_type": "ARTICLE", "body": "正文内容"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_publication_history_and_metrics(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    content_id = await _create_content(client, workspace_id)

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publications"
    )
    assert response.status_code == 200, response.text
    assert response.json() == []

    response = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish",
        json={
            "platform": "WECHAT",
            "publish_url": "https://example.com/post/1",
            "external_post_id": f"wx-{uuid4()}",
        },
    )
    assert response.status_code == 201, response.text
    publication = response.json()
    publication_id = publication["id"]
    assert publication["platform"] == "WECHAT"

    second = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish",
        json={"platform": "ZHIHU", "publish_url": "https://example.com/post/2"},
    )
    assert second.status_code == 201, second.text

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publications"
    )
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["id"] for row in rows] == [second.json()["id"], publication_id]

    for bucket, views in (("24H", 240), ("1H", 40), ("7D", 800)):
        response = await client.post(
            f"{API}/workspaces/{workspace_id}/publications/{publication_id}/metrics",
            json={"age_bucket": bucket, "views": views, "likes": 5, "saves": 2},
        )
        assert response.status_code == 200, response.text

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/publications/{publication_id}/metrics"
    )
    assert response.status_code == 200, response.text
    snapshots = response.json()
    assert [row["age_bucket"] for row in snapshots] == ["1H", "24H", "7D"]
    assert snapshots[0]["views"] == 40
    assert snapshots[0]["engagement_rate"] is not None


async def test_publication_reads_are_workspace_scoped(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    response = await client.get(f"{API}/workspaces/{workspace_id}/contents/{uuid4()}/publications")
    assert response.status_code == 404
    assert response.json()["code"] == "CONTENT_NOT_FOUND"

    response = await client.get(f"{API}/workspaces/{workspace_id}/publications/{uuid4()}/metrics")
    assert response.status_code == 404
    assert response.json()["code"] == "PUBLICATION_NOT_FOUND"

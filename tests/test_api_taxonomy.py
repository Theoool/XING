"""P1 内容组织：标签、资产标签、集合。"""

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
    response = await client.post(f"{API}/workspaces", json={"name": f"taxonomy-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _import_asset(client: AsyncClient, workspace_id: str) -> str:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import",
        json={
            "title": "标签测试资产",
            "text": "这是一段用于标签测试的内容。" * 30,
            "asset_type": "NOTE",
            "asset_kind": "SOURCE",
            "source_type": "PASTE",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["asset"]["id"]


async def test_tags_and_asset_tags(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    topic = await client.post(
        f"{API}/workspaces/{workspace_id}/taxonomy/tags",
        json={"dimension": "TOPIC", "name": "AI 工具"},
    )
    assert topic.status_code == 201, topic.text
    audience = await client.post(
        f"{API}/workspaces/{workspace_id}/taxonomy/tags",
        json={"dimension": "AUDIENCE", "name": "独立开发者"},
    )
    assert audience.status_code == 201, audience.text

    listed = await client.get(f"{API}/workspaces/{workspace_id}/taxonomy/tags")
    assert listed.status_code == 200, listed.text
    assert len(listed.json()) == 2

    asset_id = await _import_asset(client, workspace_id)
    set_tags = await client.put(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/tags",
        json={"tag_ids": [topic.json()["id"], audience.json()["id"]]},
    )
    assert set_tags.status_code == 200, set_tags.text
    assert {row["name"] for row in set_tags.json()} == {"AI 工具", "独立开发者"}

    got = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/tags"
    )
    assert got.status_code == 200, got.text
    assert len(got.json()) == 2


async def test_collection_assignment_and_filter(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    collection = await client.post(
        f"{API}/workspaces/{workspace_id}/collections",
        json={"name": "AI 组织观察", "kind": "SERIES"},
    )
    assert collection.status_code == 201, collection.text

    asset_id = await _import_asset(client, workspace_id)
    patched = await client.patch(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}",
        json={"collection_id": collection.json()["id"]},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["collection_id"] == collection.json()["id"]

    listed = await client.get(
        f"{API}/workspaces/{workspace_id}/collections/{collection.json()['id']}/assets"
    )
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [asset_id]

    filtered = await client.get(
        f"{API}/workspaces/{workspace_id}/assets",
        params={"collection_id": collection.json()["id"]},
    )
    assert filtered.status_code == 200, filtered.text
    assert [row["id"] for row in filtered.json()] == [asset_id]


async def test_tag_cap_is_enforced(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    asset_id = await _import_asset(client, workspace_id)
    tag_ids = []
    for index in range(9):
        created = await client.post(
            f"{API}/workspaces/{workspace_id}/taxonomy/tags",
            json={"dimension": "TOPIC", "name": f"标签 {index}"},
        )
        assert created.status_code == 201, created.text
        tag_ids.append(created.json()["id"])

    response = await client.put(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/tags",
        json={"tag_ids": tag_ids},
    )
    assert response.status_code == 422

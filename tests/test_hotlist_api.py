"""热榜接口：公共读数与「推进调研」的租户边界。"""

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
    response = await client.post(f"{API}/workspaces", json={"name": f"hotlist-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def test_list_platforms_and_board(client: AsyncClient) -> None:
    platforms = await client.get(f"{API}/hotlist/platforms")
    assert platforms.status_code == 200, platforms.text
    rows = platforms.json()
    assert any(row["platform"] == "weibo" for row in rows)

    board = await client.get(f"{API}/hotlist/items", params={"platform": "weibo", "limit": 10})
    assert board.status_code == 200, board.text
    payload = board.json()
    assert payload["platform"] == "weibo"
    assert isinstance(payload["items"], list)


async def test_unknown_platform_404(client: AsyncClient) -> None:
    response = await client.get(f"{API}/hotlist/items", params={"platform": "no-such-board"})
    assert response.status_code == 404


async def test_research_is_idempotent(client: AsyncClient, workspace: dict) -> None:
    board = await client.get(f"{API}/hotlist/items", params={"platform": "weibo", "limit": 10})
    items = board.json()["items"]
    if not items:
        pytest.skip("本地还没有采集到热榜数据")

    item_id = items[0]["id"]
    first = await client.post(
        f"{API}/workspaces/{workspace['id']}/hotlist/{item_id}/research"
    )
    assert first.status_code == 200, first.text
    created = first.json()
    assert created["event_id"] and created["task_id"]

    second = await client.post(
        f"{API}/workspaces/{workspace['id']}/hotlist/{item_id}/research"
    )
    assert second.status_code == 200, second.text
    assert second.json()["event_id"] == created["event_id"]
    assert second.json()["task_id"] == created["task_id"]
    assert second.json()["created"] is False


async def test_requires_login() -> None:
    from httpx import ASGITransport

    from xing.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"{API}/hotlist/platforms")
    assert response.status_code == 401

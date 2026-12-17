"""线索列表缓存：跨请求复用、写操作按代次失效。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.services import lead_cache, lead_service

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(
        f"{API}/workspaces", json={"name": f"lead-cache-{uuid4().hex[:8]}"}
    )
    assert response.status_code == 201, response.text
    created = response.json()
    yield created["id"]
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.begin() as conn:
            await conn.execute(
                text("delete from workspaces where id = :id"), {"id": UUID(created["id"])}
            )
    finally:
        await admin.dispose()


async def test_lead_cache_roundtrip_and_generation_invalidation() -> None:
    workspace_id = uuid4()
    gen = await lead_cache.generation(workspace_id)
    key = lead_cache.key(
        workspace_id, generation=gen, kind="hot", limit=20, window_hours=48
    )
    payload = [{"title": "缓存中的线索"}]
    await lead_cache.set(key, payload)
    assert await lead_cache.get(key) == payload

    await lead_cache.invalidate(workspace_id)
    next_gen = await lead_cache.generation(workspace_id)
    assert next_gen > gen
    next_key = lead_cache.key(
        workspace_id, generation=next_gen, kind="hot", limit=20, window_hours=48
    )
    assert next_key != key
    assert await lead_cache.get(next_key) is None


async def test_lead_endpoint_reuses_cache_and_judge_invalidates(
    client: AsyncClient, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = lead_service.list_leads
    calls = 0

    async def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return await original(*args, **kwargs)

    monkeypatch.setattr(lead_service, "list_leads", counted)
    url = f"{API}/workspaces/{workspace}/leads"
    params = {"kind": "hot", "limit": 20, "hours": 48}

    first = await client.get(url, params=params)
    assert first.status_code == 200, first.text
    assert calls == 1

    second = await client.get(url, params=params)
    assert second.status_code == 200, second.text
    assert second.json() == first.json()
    assert calls == 1, "第二次读取应直接命中结果缓存"

    judged = await client.post(f"{url}/judge", params={"kind": "hot", "limit": 1, "hours": 48})
    assert judged.status_code == 200, judged.text

    third = await client.get(url, params=params)
    assert third.status_code == 200, third.text
    assert calls == 2, "主动判定后旧代次缓存必须失效"

"""ASSET 证据是「我的旧文」，不能被当成外部热点或外部事件。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.models.event import ExternalEvent

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    created = await client.post(f"{API}/workspaces", json={"name": f"asset-ev-{uuid4()}"})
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


async def test_asset_events_are_hidden_from_hot_topics_and_default_event_list(
    client: AsyncClient, workspace: dict
) -> None:
    ws = UUID(workspace["id"])
    async with privileged_worker_session() as db:
        db.add(
            ExternalEvent(
                workspace_id=ws,
                source_type="ASSET",
                source_kind="UGC",
                external_id=f"asset:{uuid4()}",
                title="我的旧文：签字权",
                summary="签字不是技术判断，是把风险转嫁给流程。",
                raw_payload={"source_label": "我的旧文"},
            )
        )
        await db.commit()

    hot = await client.get(f"{API}/workspaces/{workspace['id']}/hot-topics")
    assert hot.status_code == 200, hot.text
    assert all(item["title"] != "我的旧文：签字权" for item in hot.json())

    listed = await client.get(f"{API}/workspaces/{workspace['id']}/events")
    assert listed.status_code == 200, listed.text
    assert all(item["source_type"] != "ASSET" for item in listed.json()["items"])

    # 显式查询仍然能看到：它是证据，只是不属于「外部世界发生了什么」。
    explicit = await client.get(
        f"{API}/workspaces/{workspace['id']}/events",
        params={"source_type": "ASSET"},
    )
    assert explicit.status_code == 200, explicit.text
    assert [item["title"] for item in explicit.json()["items"]] == ["我的旧文：签字权"]

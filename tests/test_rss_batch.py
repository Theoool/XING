"""RSS 源失效状态筛选与批量操作。"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.main import app
from xing.models.rss import RssSource
from xing.models.task import Task


async def _admin(sql: str, params: dict[str, Any] | None = None) -> None:
    engine = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(sql), params or {})
    finally:
        await engine.dispose()


@pytest.fixture
async def rss_workspace():
    """注册一个全新用户（自带一个空工作区）来跑这组断言。

    RSS 源按用户跨工作区同步（见 ``rss_service.sync_user_sources_to_workspace``）：
    共用 dev 用户时会看到别的用例留在 XING Dev 的源，状态筛选就不可能是「恰好这四个」。
    新用户没有任何历史订阅，状态集合才是确定的。
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        registered = await other.post(
            "/api/v1/auth/register",
            json={
                "email": f"rss-batch-{uuid4().hex[:12]}@wsflow.io",
                "password": "strong-password-2026",
                "display_name": "RSS 批量测试",
            },
        )
        assert registered.status_code == 201, registered.text
        body = registered.json()
        user_id = body["user"]["id"]
        workspace_id = body["workspaces"][0]["id"]
        yield other, workspace_id

    engine = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("delete from rss_sources where workspace_id = :ws"),
                {"ws": workspace_id},
            )
            await conn.execute(
                text(
                    "delete from rss_feeds f where not exists "
                    "(select 1 from rss_sources s where s.feed_id = f.id)"
                )
            )
            await conn.execute(
                text("delete from workspaces where id = :ws"), {"ws": workspace_id}
            )
            await conn.execute(text("delete from users where id = :uid"), {"uid": user_id})
    finally:
        await engine.dispose()


async def _create(client: Any, base: str, name: str) -> dict[str, Any]:
    response = await client.post(
        f"{base}/rss/sources",
        json={
            "name": name,
            "url": f"https://example.com/{uuid4().hex}.xml",
            "site_url": "https://example.com",
            "fetch_interval_minutes": 60,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_rss_state_filter_and_batch_actions(rss_workspace: tuple[AsyncClient, str]):
    client, workspace_id = rss_workspace
    base = f"/api/v1/workspaces/{workspace_id}"

    active = await _create(client, base, "正常源")
    failing = await _create(client, base, "异常源")
    invalid = await _create(client, base, "失效源")
    paused = await _create(client, base, "暂停源")
    ids = [row["id"] for row in (active, failing, invalid, paused)]
    assert {active["state"], failing["state"], invalid["state"], paused["state"]} == {"ACTIVE"}

    await _admin(
        "update rss_sources set consecutive_failures = 2, last_error = '超时' "
        "where id = :id",
        {"id": failing["id"]},
    )
    await _admin(
        "update rss_sources set status = 'PAUSED', auto_paused = true, "
        "consecutive_failures = 5, last_error = '连续失败' where id = :id",
        {"id": invalid["id"]},
    )
    updated = await client.patch(
        f"{base}/rss/sources/{paused['id']}", json={"status": "PAUSED"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["state"] == "PAUSED"

    for state, expected in (
        ("ACTIVE", {active["id"]}),
        ("FAILING", {failing["id"]}),
        ("INVALID", {invalid["id"]}),
        ("PAUSED", {paused["id"]}),
    ):
        response = await client.get(f"{base}/rss/sources", params={"state": state})
        assert response.status_code == 200, response.text
        assert {row["id"] for row in response.json()} == expected
        assert all(row["state"] == state for row in response.json())

    stats = await client.get(f"{base}/rss/stats")
    assert stats.status_code == 200, stats.text
    assert stats.json()["sources_invalid"] >= 1

    # 批量暂停仍启用的源；不存在的 ID 计入 skipped 而不是整批失败。
    missing_id = str(uuid4())
    paused_batch = await client.post(
        f"{base}/rss/sources/batch",
        json={"action": "PAUSE", "source_ids": [active["id"], missing_id]},
    )
    assert paused_batch.status_code == 200, paused_batch.text
    assert paused_batch.json()["affected"] == 1
    assert paused_batch.json()["skipped"] == 1

    # 批量恢复：失效源回到 ACTIVE，失败计数与自动暂停标记清零。
    resumed = await client.post(
        f"{base}/rss/sources/batch",
        json={"action": "RESUME", "source_ids": [active["id"], invalid["id"]]},
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["affected"] == 2
    async with privileged_worker_session() as session:
        recovered = await session.get(RssSource, UUID(invalid["id"]))
        active_row = await session.get(RssSource, UUID(active["id"]))
    assert recovered is not None and recovered.status == "ACTIVE"
    assert recovered.auto_paused is False
    assert recovered.consecutive_failures == 0
    assert active_row is not None and active_row.status == "ACTIVE"

    # 批量刷新把选中源合并进一个 collect_rss 任务。
    collected = await client.post(
        f"{base}/rss/sources/batch",
        json={"action": "COLLECT", "source_ids": [active["id"], failing["id"]]},
    )
    assert collected.status_code == 200, collected.text
    body = collected.json()
    assert body["affected"] == 2
    assert body["task_id"]
    async with privileged_worker_session() as session:
        task = await session.get(Task, UUID(body["task_id"]))
        assert task is not None
        row = (
            await session.execute(select(Task).where(Task.id == task.id))
        ).scalar_one()
        assert row.input["force"] is True
        assert set(row.input["source_ids"]) == {active["id"], failing["id"]}

    deleted = await client.post(
        f"{base}/rss/sources/batch",
        json={"action": "DELETE", "source_ids": ids[:3]},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["affected"] == 3
    remaining = await client.get(f"{base}/rss/sources")
    remaining_ids = {row["id"] for row in remaining.json()}
    assert remaining_ids.isdisjoint(set(ids[:3]))


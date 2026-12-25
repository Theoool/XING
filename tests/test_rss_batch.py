"""RSS 源失效状态筛选与批量操作。"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.db.worker import privileged_worker_session
from xing.models.rss import RssSource
from xing.models.task import Task


async def _admin(sql: str, params: dict[str, Any] | None = None) -> None:
    engine = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(sql), params or {})
    finally:
        await engine.dispose()


async def _cleanup(ids: list[str]) -> None:
    engine = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("delete from rss_sources where id = any(cast(:ids as uuid[]))"),
                {"ids": ids},
            )
            await conn.execute(
                text(
                    "delete from rss_feeds f where not exists "
                    "(select 1 from rss_sources s where s.feed_id = f.id)"
                )
            )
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


async def test_rss_state_filter_and_batch_actions(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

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

    await _cleanup(ids)

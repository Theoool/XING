"""同一用户的多个工作区互通 RSS 订阅。"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.main import app

API = "/api/v1"


@pytest.fixture
async def cleanup():
    """记录测试创建的 URL / 工作区 / 用户，结束后统一清理。"""
    state: dict[str, list[Any]] = {"urls": [], "workspaces": [], "users": []}
    yield state

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.begin() as conn:
            urls = [str(url) for url in state["urls"]]
            if urls:
                await conn.execute(
                    text("delete from rss_sources where url = any(:urls)"), {"urls": urls}
                )
                # canonical feed 是全局表，测试自己清理，避免留下孤立缓存。
                await conn.execute(
                    text("delete from rss_feeds where url = any(:urls)"), {"urls": urls}
                )
            workspaces = [UUID(str(workspace_id)) for workspace_id in state["workspaces"]]
            if workspaces:
                await conn.execute(
                    text("delete from workspaces where id = any(:ids)"),
                    {"ids": workspaces},
                )
            users = [UUID(str(user_id)) for user_id in state["users"]]
            if users:
                await conn.execute(
                    text("delete from users where id = any(:ids)"), {"ids": users}
                )
    finally:
        await admin.dispose()


async def _sql(sql: str, params: dict[str, Any] | None = None) -> None:
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.begin() as conn:
            await conn.execute(text(sql), params or {})
    finally:
        await admin.dispose()


async def _source_rows(url: str) -> list[dict[str, Any]]:
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "select id::text as id, workspace_id::text as workspace_id, "
                        "       share_group_id::text as share_group_id, "
                        "       created_by::text as created_by, "
                        "       name, status, category, fetch_interval_minutes, "
                        "       include_keywords, exclude_keywords "
                        "  from rss_sources where url = :url"
                    ),
                    {"url": url},
                )
            ).mappings().all()
        return [dict(row) for row in rows]
    finally:
        await admin.dispose()


async def _new_workspace(client: AsyncClient, cleanup: dict[str, list[Any]], prefix: str) -> str:
    response = await client.post(
        f"{API}/workspaces", json={"name": f"{prefix}-{uuid4().hex[:8]}"}
    )
    assert response.status_code == 201, response.text
    workspace_id = response.json()["id"]
    cleanup["workspaces"].append(workspace_id)
    return workspace_id


async def _create_source(
    client: AsyncClient, workspace_id: str, cleanup: dict[str, list[Any]], **overrides: Any
) -> dict[str, Any]:
    url = str(overrides.pop("url", f"https://example.com/{uuid4().hex}.xml"))
    cleanup["urls"].append(url)
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/rss/sources",
        json={
            "name": "跨工作区订阅",
            "url": url,
            "site_url": "https://example.com",
            "category": "科技",
            "fetch_interval_minutes": 60,
            **overrides,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _list_sources(client: AsyncClient, workspace_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{API}/workspaces/{workspace_id}/rss/sources")
    assert response.status_code == 200, response.text
    return response.json()


async def test_create_source_shares_to_other_editable_workspaces(client, cleanup):
    identity = await ensure_dev_identity()
    assert identity is not None
    ws_a = await _new_workspace(client, cleanup, "rss-a")
    ws_b = await _new_workspace(client, cleanup, "rss-b")
    ws_viewer = await _new_workspace(client, cleanup, "rss-viewer")
    # CURRENT 用户在这个工作区只有只读权限：不能自动写入副本。
    await _sql(
        "update workspace_members set role = 'VIEWER' "
        "where workspace_id = :ws and user_id = :uid",
        {"ws": ws_viewer, "uid": identity.user_id},
    )

    source = await _create_source(client, ws_a, cleanup)
    assert source["share_group_id"]

    rows = await _source_rows(source["url"])
    by_workspace = {row["workspace_id"]: row for row in rows}
    assert ws_a in by_workspace
    assert ws_b in by_workspace
    assert ws_viewer not in by_workspace
    assert by_workspace[ws_a]["id"] != by_workspace[ws_b]["id"]
    assert by_workspace[ws_a]["share_group_id"] == by_workspace[ws_b]["share_group_id"]
    assert by_workspace[ws_b]["created_by"] == str(identity.user_id)

    listed = await _list_sources(client, ws_b)
    shared = next(item for item in listed if item["url"] == source["url"])
    assert shared["share_group_id"] == source["share_group_id"]
    assert shared["id"] != source["id"]

    # 只读成员即使读取列表，也不会触发补齐写入。
    viewer_sources = await _list_sources(client, ws_viewer)
    assert all(item["url"] != source["url"] for item in viewer_sources)


async def test_list_sources_backfills_workspace_created_after_source(client, cleanup):
    ws_a = await _new_workspace(client, cleanup, "rss-early")
    source = await _create_source(client, ws_a, cleanup)
    ws_later = await _new_workspace(client, cleanup, "rss-later")

    # 新工作区创建时源已经存在；第一次打开列表会自动补齐副本。
    listed = await _list_sources(client, ws_later)
    shared = next(item for item in listed if item["url"] == source["url"])
    assert shared["share_group_id"] == source["share_group_id"]
    assert shared["id"] != source["id"]

    rows = await _source_rows(source["url"])
    assert any(row["workspace_id"] == ws_later for row in rows)


async def test_shared_source_update_and_delete_propagate(client, cleanup):
    ws_a = await _new_workspace(client, cleanup, "rss-a")
    ws_b = await _new_workspace(client, cleanup, "rss-b")
    source = await _create_source(client, ws_a, cleanup)

    listed_b = await _list_sources(client, ws_b)
    clone_b = next(item for item in listed_b if item["url"] == source["url"])
    patch = await client.patch(
        f"{API}/workspaces/{ws_b}/rss/sources/{clone_b['id']}",
        json={
            "name": "已同步的新名称",
            "category": "行业",
            "status": "PAUSED",
            "fetch_interval_minutes": 120,
            "include_keywords": ["AI", "模型"],
            "exclude_keywords": ["招聘"],
        },
    )
    assert patch.status_code == 200, patch.text

    listed_a = await _list_sources(client, ws_a)
    updated_a = next(item for item in listed_a if item["url"] == source["url"])
    assert updated_a["name"] == "已同步的新名称"
    assert updated_a["category"] == "行业"
    assert updated_a["status"] == "PAUSED"
    assert updated_a["fetch_interval_minutes"] == 120
    assert updated_a["include_keywords"] == ["AI", "模型"]
    assert updated_a["exclude_keywords"] == ["招聘"]

    rows = await _source_rows(source["url"])
    for row in rows:
        # 共享配置同步，但各工作区仍保留自己的采集状态字段。
        assert row["name"] == "已同步的新名称"
        assert row["status"] == "PAUSED"
        assert row["category"] == "行业"
        assert row["fetch_interval_minutes"] == 120

    deleted = await client.delete(f"{API}/workspaces/{ws_b}/rss/sources/{clone_b['id']}")
    assert deleted.status_code == 204, deleted.text

    listed_a_after = await _list_sources(client, ws_a)
    assert all(item["url"] != source["url"] for item in listed_a_after)
    assert await _source_rows(source["url"]) == []


async def test_other_users_source_is_not_shared_into_my_workspaces(client, cleanup):
    identity = await ensure_dev_identity()
    assert identity is not None
    my_workspace = await _new_workspace(client, cleanup, "rss-mine")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        email = f"rss-other-{uuid4().hex[:10]}@wsflow.io"
        registered = await other.post(
            f"{API}/auth/register",
            json={
                "email": email,
                "password": "strong-password-2026",
                "display_name": "其他用户",
            },
        )
        assert registered.status_code == 201, registered.text
        other_body = registered.json()
        other_user_id = other_body["user"]["id"]
        other_workspace = other_body["workspaces"][0]["id"]
        cleanup["users"].append(other_user_id)
        cleanup["workspaces"].append(other_workspace)

        # 让当前用户成为对方工作区的编辑者：他能在该工作区看到源，
        # 但源的 created_by 是对方，不应被同步到当前用户自己的其他工作区。
        await _sql(
            "insert into workspace_members (workspace_id, user_id, role) "
            "values (:ws, :uid, 'EDITOR')",
            {"ws": other_workspace, "uid": identity.user_id},
        )
        other_source = await _create_source(other, other_workspace, cleanup)

    mine = await _list_sources(client, my_workspace)
    assert all(item["url"] != other_source["url"] for item in mine)

    rows = await _source_rows(other_source["url"])
    assert [row["workspace_id"] for row in rows] == [other_workspace]


async def test_shared_source_collects_into_its_own_workspace(client, cleanup, monkeypatch):
    from xing.db.worker import privileged_worker_session
    from xing.models.task import Task
    from xing.rss import handler as rss_handler
    from xing.rss.fetcher import FetchedFeed
    from xing.worker.context import TaskContext
    from xing.worker.handlers import get_handler

    ws_a = await _new_workspace(client, cleanup, "rss-collect-a")
    ws_b = await _new_workspace(client, cleanup, "rss-collect-b")
    source = await _create_source(client, ws_a, cleanup)
    listed_b = await _list_sources(client, ws_b)
    clone_b = next(item for item in listed_b if item["url"] == source["url"])

    feed = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Workspace Sync</title>
    <item><title>Only in workspace B</title><link>https://example.com/b-only</link>
    <guid>b-only-1</guid><description>summary</description></item>
    </channel></rss>"""

    async def fake_fetch(url, *, etag=None, last_modified=None, timeout=None):
        return FetchedFeed(
            content=feed,
            final_url=url,
            status_code=200,
            etag=None,
            last_modified=None,
        )

    monkeypatch.setattr(rss_handler, "fetch_feed", fake_fetch)
    queued = await client.post(
        f"{API}/workspaces/{ws_b}/rss/sources/{clone_b['id']}/collect"
    )
    assert queued.status_code == 202, queued.text
    async with privileged_worker_session() as session:
        task = await session.get(Task, UUID(queued.json()["id"]))
    assert task is not None
    fn = get_handler("collect_rss")
    assert fn is not None
    result = await fn(TaskContext.from_task(task))
    assert result["inserted_count"] == 1

    items_b = await client.get(f"{API}/workspaces/{ws_b}/rss/items")
    assert items_b.status_code == 200, items_b.text
    assert any(item["title"] == "Only in workspace B" for item in items_b.json()["items"])

    items_a = await client.get(f"{API}/workspaces/{ws_a}/rss/items")
    assert items_a.status_code == 200, items_a.text
    assert all(item["title"] != "Only in workspace B" for item in items_a.json()["items"])


async def test_viewer_workspace_clone_is_read_only_at_rls_layer(client, cleanup):
    from sqlalchemy.exc import DBAPIError

    identity = await ensure_dev_identity()
    assert identity is not None
    ws_source = await _new_workspace(client, cleanup, "rss-rls-source")
    ws_viewer = await _new_workspace(client, cleanup, "rss-rls-viewer")
    await _create_source(client, ws_source, cleanup)
    rows = await _source_rows(cleanup["urls"][-1])
    viewer_row = next(row for row in rows if row["workspace_id"] == ws_viewer)

    # 先创建副本，再把当前用户降为只读。允许跨工作区看见自己的源，
    # 但 RESTRICTIVE 写守卫仍必须挡住修改。
    await _sql(
        "update workspace_members set role = 'VIEWER' "
        "where workspace_id = :ws and user_id = :uid",
        {"ws": ws_viewer, "uid": identity.user_id},
    )
    app_engine = create_async_engine(settings.database_url, poolclass=NullPool)
    try:
        async with app_engine.begin() as conn:
            await conn.execute(
                text(
                    "select set_config('app.user_id', :uid, true), "
                    "       set_config('app.workspace_id', :ws, true)"
                ),
                {"uid": str(identity.user_id), "ws": ws_source},
            )
            with pytest.raises(DBAPIError):
                await conn.execute(
                    text("update rss_sources set name = '越权修改' where id = :id"),
                    {"id": viewer_row["id"]},
                )
    finally:
        await app_engine.dispose()


async def test_canonical_feed_is_fetched_once_across_workspaces(client, cleanup, monkeypatch):
    from xing.db.worker import privileged_worker_session
    from xing.models.rss import RssFeed, RssFeedItem, RssSource
    from xing.models.task import Task
    from xing.rss import handler as rss_handler
    from xing.rss.fetcher import FetchedFeed
    from xing.worker.context import TaskContext
    from xing.worker.handlers import get_handler

    identity = await ensure_dev_identity()
    assert identity is not None
    ws_a = await _new_workspace(client, cleanup, "rss-canon-a")
    ws_b = await _new_workspace(client, cleanup, "rss-canon-b")
    source = await _create_source(client, ws_a, cleanup)
    listed_b = await _list_sources(client, ws_b)
    clone_b = next(item for item in listed_b if item["url"] == source["url"])

    feed_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Canonical Feed</title>
    <item><title>Canonical 共享条目</title><link>https://example.com/canon-1</link>
    <guid>canon-1</guid><description>摘要</description></item>
    </channel></rss>""".encode()
    calls: list[str] = []

    async def fake_fetch(url, *, etag=None, last_modified=None, timeout=None):
        calls.append(url)
        return FetchedFeed(
            content=feed_xml,
            final_url=url,
            status_code=200,
            etag='"canon-v1"',
            last_modified=None,
        )

    monkeypatch.setattr(rss_handler, "fetch_feed", fake_fetch)

    async def run_scheduled(workspace_id: str, source_id: str) -> dict[str, Any]:
        async with privileged_worker_session() as session:
            task = Task(
                workspace_id=UUID(workspace_id),
                task_type="collect_rss",
                priority=0,
                input={"source_id": source_id, "trigger": "SCHEDULE", "force": False},
                created_by=identity.user_id,
            )
            session.add(task)
            await session.commit()
            await session.refresh(task)
        fn = get_handler("collect_rss")
        assert fn is not None
        return await fn(TaskContext.from_task(task))

    result_a = await run_scheduled(ws_a, source["id"])
    assert result_a["inserted_count"] == 1
    result_b = await run_scheduled(ws_b, clone_b["id"])
    assert result_b["inserted_count"] == 1
    assert result_b.get("cache_hit") is True
    # 第二个工作区复用缓存，没有再发一次 HTTP。
    assert len(calls) == 1

    async with privileged_worker_session() as session:
        sources = (
            await session.execute(select(RssSource).where(RssSource.url == source["url"]))
        ).scalars().all()
        # dev 身份在默认工作区也会得到一份副本；关键是同 URL 的订阅共享同一个 feed。
        assert len(sources) >= 2
        assert len({row.feed_id for row in sources}) == 1
        feed = await session.get(RssFeed, sources[0].feed_id)
        assert feed is not None
        assert feed.last_fetched_at is not None
        cached = (
            await session.execute(select(RssFeedItem).where(RssFeedItem.feed_id == feed.id))
        ).scalars().all()
        assert len(cached) == 1

    for workspace_id in (ws_a, ws_b):
        items = await client.get(f"{API}/workspaces/{workspace_id}/rss/items")
        assert items.status_code == 200, items.text
        assert [item["title"] for item in items.json()["items"]] == ["Canonical 共享条目"]



async def test_feed_failure_backoff_is_shared_across_workspaces(client, cleanup, monkeypatch):
    from xing.core.errors import NonRetryableError
    from xing.db.worker import privileged_worker_session
    from xing.models.task import Task
    from xing.rss import handler as rss_handler
    from xing.rss.fetcher import FeedFetchError
    from xing.worker.context import TaskContext
    from xing.worker.handlers import get_handler

    identity = await ensure_dev_identity()
    assert identity is not None
    ws_a = await _new_workspace(client, cleanup, "rss-fail-a")
    ws_b = await _new_workspace(client, cleanup, "rss-fail-b")
    source = await _create_source(client, ws_a, cleanup)
    listed_b = await _list_sources(client, ws_b)
    clone_b = next(item for item in listed_b if item["url"] == source["url"])
    monkeypatch.setattr(settings, "rss_auto_pause_after_failures", 1)
    calls: list[str] = []

    async def failing_fetch(url, *, etag=None, last_modified=None, timeout=None):
        calls.append(url)
        raise FeedFetchError("目标站点返回 404", status_code=404)

    monkeypatch.setattr(rss_handler, "fetch_feed", failing_fetch)

    async def run_scheduled(workspace_id: str, source_id: str) -> None:
        async with privileged_worker_session() as session:
            task = Task(
                workspace_id=UUID(workspace_id),
                task_type="collect_rss",
                priority=0,
                input={"source_id": source_id, "trigger": "SCHEDULE", "force": False},
                created_by=identity.user_id,
            )
            session.add(task)
            await session.commit()
            await session.refresh(task)
        fn = get_handler("collect_rss")
        assert fn is not None
        with pytest.raises(NonRetryableError):
            await fn(TaskContext.from_task(task))

    await run_scheduled(ws_a, source["id"])
    await run_scheduled(ws_b, clone_b["id"])
    # 第二个工作区命中 feed 级失败退避，不再向对方站点打第二次。
    assert len(calls) == 1

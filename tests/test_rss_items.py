"""RSS 订阅的阅读侧：能看到采集了什么，并能把其中一条变成资产。

订阅功能如果只有「源列表 + 抓取成功/失败」，用户没法判断这个源值不值得留。
这里守三件事：

- 列表能按源筛、按未导入筛，并带上「已导入」指针；
- 导入是幂等的，点两次不会产生两篇资产；
- 抓不到原文时退回摘要，并在正文里写明「只有摘要」，而不是产出一篇空稿。
"""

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
    response = await client.post(f"{API}/workspaces", json={"name": f"rss-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _source(client: AsyncClient, workspace_id: str, name: str = "测试源") -> str:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/rss/sources",
        json={"name": name, "url": f"https://example.com/{uuid4()}.xml"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _event(
    workspace_id: str,
    source_id: str,
    *,
    title: str,
    summary: str | None = "摘要内容",
    url: str | None = None,
) -> str:
    """直接落库。走采集链路会真的发 HTTP 请求，测试不该依赖网络。"""
    async with privileged_worker_session() as session:
        event = ExternalEvent(
            workspace_id=UUID(workspace_id),
            source_type="RSS",
            source_kind="MEDIA",
            external_id=f"ext-{uuid4()}",
            title=title,
            summary=summary,
            url=url,
            rss_source_id=UUID(source_id),
        )
        session.add(event)
        await session.commit()
        await session.refresh(event)
        return str(event.id)


async def test_list_items_filters_by_source_and_import_state(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    first = await _source(client, workspace_id, "源 A")
    second = await _source(client, workspace_id, "源 B")
    await _event(workspace_id, first, title="A 的第一条")
    await _event(workspace_id, first, title="A 的第二条")
    await _event(workspace_id, second, title="B 的第一条")

    all_rows = await client.get(f"{API}/workspaces/{workspace_id}/rss/items")
    assert all_rows.status_code == 200, all_rows.text
    payload = all_rows.json()
    assert payload["total"] == 3
    assert {row["source_name"] for row in payload["items"]} == {"源 A", "源 B"}
    # 列表不返回 raw_payload：它是 feed 解析的中间产物，对用户没有意义。
    assert "raw_payload" not in payload["items"][0]

    only_first = await client.get(
        f"{API}/workspaces/{workspace_id}/rss/items", params={"source_id": first}
    )
    assert only_first.json()["total"] == 2
    assert all(row["source_id"] == first for row in only_first.json()["items"])

    searched = await client.get(
        f"{API}/workspaces/{workspace_id}/rss/items", params={"q": "第二条"}
    )
    assert searched.json()["total"] == 1
    assert searched.json()["items"][0]["title"] == "A 的第二条"

    assert (await client.get(f"{API}/workspaces/{workspace_id}/rss/items")).json()["items"][0][
        "imported_content_id"
    ] is None


async def test_import_item_is_idempotent_and_falls_back_to_summary(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    source = await _source(client, workspace_id)
    # url 为空：不触发抓取，直接走「摘要建资产」的退路。
    item = await _event(
        workspace_id, source, title="一条只有摘要的新闻", summary="这是导语。"
    )

    first = await client.post(
        f"{API}/workspaces/{workspace_id}/rss/items/{item}/import"
    )
    assert first.status_code == 200, first.text
    asset_id = first.json()["asset"]["id"]
    assert first.json()["asset"]["source_type"] == "IMPORT"

    body = await client.get(f"{API}/workspaces/{workspace_id}/assets/{asset_id}/versions")
    assert body.status_code == 200, body.text
    text_body = body.json()[0]["body"]
    assert "这是导语。" in text_body
    assert "仅含摘要" in text_body

    second = await client.post(
        f"{API}/workspaces/{workspace_id}/rss/items/{item}/import"
    )
    assert second.status_code == 200, second.text
    assert second.json()["asset"]["id"] == asset_id

    listed = await client.get(
        f"{API}/workspaces/{workspace_id}/rss/items", params={"only_unimported": "true"}
    )
    assert listed.json()["total"] == 0

    all_rows = await client.get(f"{API}/workspaces/{workspace_id}/rss/items")
    assert all_rows.json()["items"][0]["imported_content_id"] == asset_id


async def test_import_unknown_item_is_404(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    missing = await client.post(
        f"{API}/workspaces/{workspace_id}/rss/items/{uuid4()}/import"
    )
    assert missing.status_code == 404, missing.text
    assert missing.json()["code"] == "RSS_ITEM_NOT_FOUND"

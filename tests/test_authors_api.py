"""作者追踪 REST API（T1.3）：/workspaces/{ws}/authors 全套端点。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.session import SessionLocal, bind_browser_agent_rls
from xing.schemas.browser_author_sync import AuthorSyncCompleteIn, AuthorWorkItem
from xing.services import author_service
from xing.services.browser_device_service import BrowserDeviceContext

API = "/api/v1"
AUTHOR_ID = "MS4wLjABAAAA_rest_api_test"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(
        f"{API}/workspaces", json={"name": f"pytest-authors-api-{uuid4()}"}
    )
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _pair(client: AsyncClient, workspace_id: str) -> tuple[str, str]:
    code = await client.post(
        f"{API}/workspaces/{workspace_id}/browser-devices/pairing-codes",
        json={"device_name_hint": "authors-api-test"},
    )
    assert code.status_code == 201, code.text
    paired = await client.post(
        f"{API}/browser-agent/pair",
        json={
            "code": code.json()["code"],
            "device_name": "authors-api-test",
            "agent_version": "t1.3-test",
            "os": "win32",
            "capabilities": {"author_sync": ["douyin"]},
        },
    )
    assert paired.status_code == 200, paired.text
    body = paired.json()
    return body["device_id"], body["token"]


async def _account(client: AsyncClient, workspace_id: str, device_id: str) -> str:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/platform-accounts",
        json={
            "device_id": device_id,
            "platform": "DOUYIN",
            "profile_key": "douyin-main",
            "display_name": "抖音主号",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _complete_one_sync(workspace_id: str, device_id: str) -> None:
    """模拟 browser-worker：claim → complete（写入一条作品 + 快照）。"""
    device = BrowserDeviceContext(
        device_id=UUID(device_id), workspace_id=UUID(workspace_id), name="authors-api-test"
    )
    async with SessionLocal() as session:
        await bind_browser_agent_rls(
            session, device_id=UUID(device_id), workspace_id=UUID(workspace_id)
        )
        claimed = await author_service.claim_next_author_sync(session, device)
        assert claimed is not None
        payload = AuthorSyncCompleteIn(
            lease_id=claimed.lease_id,
            fencing_token=claimed.fencing_token,
            outcome="SUCCEEDED",
            items=[
                AuthorWorkItem(
                    work_id="7718419648505398651",
                    url="https://www.douyin.com/video/7718419648505398651",
                    title="双休我来了",
                    description="双休我来了",
                    duration_ms=9078,
                    stats={"likes": 3230, "comments": 35, "shares": 107, "saves": 183},
                )
            ],
            has_more=False,
        )
        await author_service.complete_author_sync(
            session, device, job_id=claimed.id, payload=payload
        )


async def test_create_wechat_author_by_name(client: AsyncClient, workspace: dict) -> None:
    """不需要 __biz：直接按公众号名称创建，worker 后续用 searchbiz 解析。"""
    ws = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{ws}/authors",
        json={"platform": "wechat_mp", "nickname": "某公众号"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["platform"] == "wechat_mp"
    assert body["platform_author_id"].startswith("pending:wechat:")
    assert body["nickname"] == "某公众号"


async def test_authors_api_full_flow(client: AsyncClient, workspace: dict) -> None:
    ws = workspace["id"]
    device_id, _ = await _pair(client, ws)
    await _account(client, ws, device_id)

    bad = await client.post(
        f"{API}/workspaces/{ws}/authors", json={"url": "https://example.com/nope"}
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "AUTHOR_URL_UNRECOGNIZED"

    created = await client.post(
        f"{API}/workspaces/{ws}/authors",
        json={"url": f"https://www.douyin.com/user/{AUTHOR_ID}"},
    )
    assert created.status_code == 201, created.text
    author = created.json()
    author_id = author["id"]
    assert author["platform"] == "douyin"
    assert author["platform_author_id"] == AUTHOR_ID
    assert author["status"] == "ACTIVE"

    listed = await client.get(f"{API}/workspaces/{ws}/authors")
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [author_id]

    detail = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}")
    assert detail.status_code == 200
    assert detail.json()["id"] == author_id

    patched = await client.patch(
        f"{API}/workspaces/{ws}/authors/{author_id}",
        json={"auto_chase": True, "sync_interval_seconds": 3600},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["auto_chase"] is True
    assert patched.json()["sync_interval_seconds"] == 3600

    await _complete_one_sync(ws, device_id)

    works = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works")
    assert works.status_code == 200, works.text
    body = works.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["platform_work_id"] == "7718419648505398651"
    assert body["items"][0]["latest_stats"]["likes"] == 3230
    assert body["next_cursor"] is None

    work_id = body["items"][0]["id"]
    snaps = await client.get(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work_id}/snapshots"
    )
    assert snaps.status_code == 200, snaps.text
    assert len(snaps.json()) == 1
    assert snaps.json()[0]["stats"]["likes"] == 3230

    synced = await client.post(f"{API}/workspaces/{ws}/authors/{author_id}/sync")
    assert synced.status_code == 202, synced.text
    assert synced.json()["job_id"]

    again = await client.post(f"{API}/workspaces/{ws}/authors/{author_id}/sync")
    assert again.status_code == 409
    assert again.json()["code"] == "AUTHOR_SYNC_NOT_QUEUED"

    deleted = await client.delete(f"{API}/workspaces/{ws}/authors/{author_id}")
    assert deleted.status_code == 204
    gone = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}")
    assert gone.status_code == 404
    assert gone.json()["code"] == "AUTHOR_NOT_FOUND"
"""T1.9 端到端：添加作者 → 同步 → 作品 → 最新快照。"""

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
AUTHOR_ID = "MS4wLjABAAAA_e2e_test"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-e2e-{uuid4()}"})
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
        json={"device_name_hint": "e2e-test"},
    )
    assert code.status_code == 201, code.text
    paired = await client.post(
        f"{API}/browser-agent/pair",
        json={
            "code": code.json()["code"],
            "device_name": "e2e-test",
            "agent_version": "t1.9-test",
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


async def _complete_sync(workspace_id: str, device_id: str) -> None:
    device = BrowserDeviceContext(
        device_id=UUID(device_id), workspace_id=UUID(workspace_id), name="e2e-test"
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
                    media={"video_url": "https://v9-dy-o.zjcdn.com/video.mp4"},
                )
            ],
            has_more=False,
        )
        await author_service.complete_author_sync(
            session, device, job_id=claimed.id, payload=payload
        )


async def test_author_tracking_end_to_end(client: AsyncClient, workspace: dict) -> None:
    ws = workspace["id"]
    device_id, _ = await _pair(client, ws)
    await _account(client, ws, device_id)

    # 1) 添加作者（立即排一个 MANUAL 同步任务）
    created = await client.post(
        f"{API}/workspaces/{ws}/authors",
        json={"url": f"https://www.douyin.com/user/{AUTHOR_ID}"},
    )
    assert created.status_code == 201, created.text
    author_id = created.json()["id"]

    # 2) 模拟 browser-worker 领取并提交一页作品（带视频直链）
    await _complete_sync(ws, device_id)

    # 3) 作品可见、带最新快照
    works = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works")
    assert works.status_code == 200, works.text
    items = works.json()["items"]
    assert len(items) == 1
    work = items[0]
    assert work["latest_stats"]["likes"] == 3230

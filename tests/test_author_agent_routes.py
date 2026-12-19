"""browser-agent 作者同步协议（T1.2）：claim / heartbeat / complete 的路由层契约。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.db.session import SessionLocal, bind_rls
from xing.schemas.author import AuthorCreateIn
from xing.services import author_service

API = "/api/v1"
AUTHOR_ID = "MS4wLjABAAAA_agent_routes_test"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-author-{uuid4()}"})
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
        json={"device_name_hint": "author-test"},
    )
    assert code.status_code == 201, code.text
    paired = await client.post(
        f"{API}/browser-agent/pair",
        json={
            "code": code.json()["code"],
            "device_name": "author-test",
            "agent_version": "t1.2-test",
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


async def _create_author(workspace_id: str) -> UUID:
    identity = await ensure_dev_identity()
    assert identity is not None
    async with SessionLocal() as session:
        await bind_rls(
            session, user_id=identity.user_id, workspace_id=UUID(workspace_id)
        )
        author = await author_service.create_tracked_author(
            session,
            workspace_id=UUID(workspace_id),
            user_id=identity.user_id,
            payload=AuthorCreateIn(url=f"https://www.douyin.com/user/{AUTHOR_ID}"),
        )
        return author.id


async def test_author_sync_claim_heartbeat_complete(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    device_id, token = await _pair(client, ws)
    await _account(client, ws, device_id)
    author_id = await _create_author(ws)
    headers = {"Authorization": f"Bearer {token}"}

    claim = await client.post(f"{API}/browser-agent/author-sync/claim", headers=headers)
    assert claim.status_code == 200, claim.text
    job = claim.json()
    assert job is not None
    assert job["author_id"] == str(author_id)
    assert job["platform"] == "douyin"
    assert job["platform_author_id"] == AUTHOR_ID
    assert job["page_limit"] == 1
    assert job["fencing_token"] == 1
    assert job["account"]["profile_key"] == "douyin-main"

    hb = await client.post(
        f"{API}/browser-agent/author-sync/{job['id']}/heartbeat",
        headers=headers,
        json={"lease_id": job["lease_id"], "fencing_token": job["fencing_token"]},
    )
    assert hb.status_code == 200, hb.text
    assert hb.json()["lease_expires_at"]

    done = await client.post(
        f"{API}/browser-agent/author-sync/{job['id']}/complete",
        headers=headers,
        json={
            "lease_id": job["lease_id"],
            "fencing_token": job["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [
                {
                    "work_id": "7718419648505398651",
                    "url": "https://www.douyin.com/video/7718419648505398651",
                    "title": "双休我来了",
                    "stats": {"likes": 3230, "comments": 35, "shares": 107, "saves": 183},
                }
            ],
            "has_more": False,
        },
    )
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "SUCCEEDED"
    assert done.json()["attempt_count"] == 1

    again = await client.post(f"{API}/browser-agent/author-sync/claim", headers=headers)
    assert again.status_code == 200
    assert again.json() is None


async def test_author_sync_claim_requires_device_token(
    client: AsyncClient, workspace: dict
) -> None:
    response = await client.post(f"{API}/browser-agent/author-sync/claim")
    assert response.status_code == 401
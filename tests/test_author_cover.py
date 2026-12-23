"""作者作品封面：白名单校验 + 同步时拷进 MinIO + 幂等。"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.test_author_agent_routes import _account, _create_author, _pair
from xing.core.config import settings
from xing.services import author_cover

API = "/api/v1"
COVER_URL = "https://p3-pc-sign.douyinpic.com/cover.jpeg?x=1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-cover-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


def test_cover_url_allowlist() -> None:
    assert author_cover.is_allowed_cover_url("douyin", COVER_URL)
    assert author_cover.is_allowed_cover_url("wechat_mp", "https://mmbiz.qpic.cn/mmbiz_jpg/x/0")
    # 非白名单 / 后缀被冒充 / 内网 / 非 http / 平台不匹配 —— 一律不下载
    assert not author_cover.is_allowed_cover_url("douyin", "https://evil.example/cover.jpg")
    assert not author_cover.is_allowed_cover_url("douyin", "https://douyinpic.com.evil.example/x.jpg")
    assert not author_cover.is_allowed_cover_url("douyin", "http://127.0.0.1/x.jpg")
    assert not author_cover.is_allowed_cover_url("douyin", "file:///etc/passwd")
    assert not author_cover.is_allowed_cover_url("wechat_mp", COVER_URL)


async def _complete_author_sync(
    client: AsyncClient, ws: str, headers: dict[str, str], cover_url: str | None
) -> dict:
    claim = await client.post(f"{API}/browser-agent/author-sync/claim", headers=headers)
    job = claim.json()
    assert job is not None
    item: dict[str, object] = {
        "work_id": "7718419648505398651",
        "url": "https://www.douyin.com/video/7718419648505398651",
        "title": "双休我来了",
        "stats": {"likes": 3230, "comments": 35},
    }
    if cover_url is not None:
        item["cover_url"] = cover_url
    done = await client.post(
        f"{API}/browser-agent/author-sync/{job['id']}/complete",
        headers=headers,
        json={
            "lease_id": job["lease_id"],
            "fencing_token": job["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [item],
            "has_more": False,
        },
    )
    assert done.status_code == 200, done.text
    return done.json()


async def test_cover_is_cached_to_storage_and_returned(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = workspace["id"]
    device_id, token = await _pair(client, ws)
    await _account(client, ws, device_id)
    author_id = await _create_author(ws)
    headers = {"Authorization": f"Bearer {token}"}

    calls: list[str] = []

    async def fake_download(platform: str, url: str) -> tuple[bytes, str]:
        calls.append(url)
        assert platform == "douyin"
        return b"\xff\xd8\xff\xe0fake-jpeg", "image/jpeg"

    monkeypatch.setattr(author_cover, "_download_cover", fake_download)

    done = await _complete_author_sync(client, ws, headers, COVER_URL)
    assert done["state"] == "SUCCEEDED"
    assert calls == [COVER_URL]

    works = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works")
    assert works.status_code == 200, works.text
    item = works.json()["items"][0]
    assert item["cover_key"].startswith(f"author-covers/{ws}/")
    assert item["cover_url"] and item["cover_url"].startswith("http")

    # 再同步一次同一条作品：cover_key 已有 → 不重复下载
    again = await client.post(f"{API}/workspaces/{ws}/authors/{author_id}/sync")
    assert again.status_code == 202, again.text
    await _complete_author_sync(client, ws, headers, COVER_URL)
    assert calls == [COVER_URL]


async def test_disallowed_cover_url_is_skipped_without_failing_sync(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    device_id, token = await _pair(client, ws)
    await _account(client, ws, device_id)
    author_id = await _create_author(ws)
    headers = {"Authorization": f"Bearer {token}"}

    done = await _complete_author_sync(client, ws, headers, "https://evil.example/cover.jpg")
    assert done["state"] == "SUCCEEDED"  # 同步不受影响

    works = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works")
    item = works.json()["items"][0]
    assert item["cover_key"] is None
    assert item["cover_url"] is None

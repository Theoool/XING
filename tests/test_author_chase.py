"""T1.6：作者作品「追爆款」—— chase 路由 + ingest_author_work handler。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.session import SessionLocal, bind_browser_agent_rls
from xing.db.worker import privileged_worker_session
from xing.models.task import Task
from xing.schemas.browser_author_sync import AuthorSyncCompleteIn, AuthorWorkItem
from xing.services import author_service
from xing.services.browser_device_service import BrowserDeviceContext
from xing.worker.context import TaskContext
from xing.worker.handlers import get_handler

API = "/api/v1"
AUTHOR_ID = "MS4wLjABAAAA_chase_test"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(
        f"{API}/workspaces", json={"name": f"pytest-chase-{uuid4()}"}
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
        json={"device_name_hint": "chase-test"},
    )
    assert code.status_code == 201, code.text
    paired = await client.post(
        f"{API}/browser-agent/pair",
        json={
            "code": code.json()["code"],
            "device_name": "chase-test",
            "agent_version": "t1.6-test",
            "os": "win32",
            "capabilities": {"author_sync": ["douyin"]},
        },
    )
    assert paired.status_code == 200, paired.text
    body = paired.json()
    return body["device_id"], body["token"]


async def _account(
    client: AsyncClient,
    workspace_id: str,
    device_id: str,
    *,
    platform: str = "DOUYIN",
    profile_key: str = "douyin-main",
    display_name: str = "抖音主号",
) -> str:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/platform-accounts",
        json={
            "device_id": device_id,
            "platform": platform,
            "profile_key": profile_key,
            "display_name": display_name,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _complete_sync_with_video(workspace_id: str, device_id: str) -> None:
    device = BrowserDeviceContext(
        device_id=UUID(device_id), workspace_id=UUID(workspace_id), name="chase-test"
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


async def _load_task(task_id: str) -> Task:
    async with privileged_worker_session() as session:
        task = await session.get(Task, UUID(task_id))
    assert task is not None
    return task


async def test_chase_author_work_ingests_video_and_queues_transcribe(
    client: AsyncClient, workspace: dict, monkeypatch
) -> None:
    ws = workspace["id"]
    device_id, _ = await _pair(client, ws)
    await _account(client, ws, device_id)
    created = await client.post(
        f"{API}/workspaces/{ws}/authors",
        json={"url": f"https://www.douyin.com/user/{AUTHOR_ID}"},
    )
    assert created.status_code == 201, created.text
    author_id = created.json()["id"]
    await _complete_sync_with_video(ws, device_id)

    works = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works")
    assert works.status_code == 200, works.text
    work = works.json()["items"][0]

    called: list[list[str]] = []

    async def fake_download(urls):
        called.append(list(urls))
        return b"fake-douyin-video", "video/mp4"

    monkeypatch.setattr("xing.viral.handler.download_author_work_video", fake_download)

    chase = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work['id']}/chase"
    )
    assert chase.status_code == 202, chase.text
    body = chase.json()
    report_id = body["report_id"]
    task_id = body["task_id"]
    assert task_id

    task = await _load_task(task_id)
    assert task.task_type == "ingest_author_work"

    # 同一作品再追一次 → 幂等，返回同一份报告
    again = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work['id']}/chase"
    )
    assert again.status_code == 202
    assert again.json()["report_id"] == report_id

    handler = get_handler("ingest_author_work")
    assert handler is not None
    result = await handler(TaskContext.from_task(task))
    assert called and called[0] == ["https://v9-dy-o.zjcdn.com/video.mp4"]
    assert result["media_size"] == len(b"fake-douyin-video")

    report = await client.get(f"{API}/workspaces/{ws}/viral-reports/{report_id}")
    assert report.status_code == 200, report.text
    data = report.json()
    assert data["media_kind"] == "VIDEO"
    assert data["status"] == "QUEUED"
    assert data["media_size"] == len(b"fake-douyin-video")
    assert data["video_task_id"] == result["video_task_id"]
    assert data["title"] == "双休我来了"
    assert data["metrics"]["likes"] == 3230

    next_task = await _load_task(result["video_task_id"])
    assert next_task.task_type == "transcribe_viral_video"


async def _complete_wechat_sync(workspace_id: str, device_id: str) -> None:
    device = BrowserDeviceContext(
        device_id=UUID(device_id), workspace_id=UUID(workspace_id), name="chase-test"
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
                    work_id="2247483647",
                    url=(
                        "https://mp.weixin.qq.com/s?__biz=MzA3NDk1NjY4NQ=="
                        "&mid=2247483647&idx=1&sn=abc"
                    ),
                    title="公众号标题",
                    description="摘要只有一句",
                    media_kind="article",
                )
            ],
            has_more=False,
        )
        await author_service.complete_author_sync(
            session, device, job_id=claimed.id, payload=payload
        )


async def test_wechat_article_chase_uses_full_text(
    client: AsyncClient, workspace: dict, monkeypatch
) -> None:
    """T2.2：公众号文章（无视频）→ 用 fetch_viral_link 补全文 → TEXT 报告 → analyze_viral。"""
    from xing.viral.fetcher import FetchedViralLink

    ws = workspace["id"]
    device_id, _ = await _pair(client, ws)
    await _account(
        client,
        ws,
        device_id,
        platform="WECHAT",
        profile_key="wechat-main",
        display_name="测试公众号",
    )

    created = await client.post(
        f"{API}/workspaces/{ws}/authors",
        json={
            "url": (
                "https://mp.weixin.qq.com/s?__biz=MzA3NDk1NjY4NQ=="
                "&mid=2247483647&idx=1&sn=abc"
            )
        },
    )
    assert created.status_code == 201, created.text
    author = created.json()
    assert author["platform"] == "wechat_mp"
    assert author["platform_author_id"] == "MzA3NDk1NjY4NQ=="
    author_id = author["id"]

    await _complete_wechat_sync(ws, device_id)
    works = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works")
    assert works.status_code == 200, works.text
    work = works.json()["items"][0]
    assert work["media_kind"] == "article"

    async def fake_fetch(url: str) -> FetchedViralLink:
        return FetchedViralLink(
            platform="wechat",
            source_url=url,
            final_url=url,
            title="公众号爆款标题",
            body="这是公众号文章全文，很长很长……",
            author="某公众号",
            metrics={},
            published_at="2026-12-12T00:00:00+00:00",
            confidence="MEDIUM",
            warnings=(),
            adapter="wechat",
        )

    monkeypatch.setattr("xing.services.viral_service.fetch_viral_link", fake_fetch)

    chase = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work['id']}/chase"
    )
    assert chase.status_code == 202, chase.text
    task = await _load_task(chase.json()["task_id"])
    assert task.task_type == "analyze_viral"

    report_id = chase.json()["report_id"]
    report = (await client.get(f"{API}/workspaces/{ws}/viral-reports/{report_id}")).json()
    assert report["media_kind"] == "TEXT"
    assert report["title"] == "公众号爆款标题"
    assert "这是公众号文章全文" in report["body"]
    assert report["author"] == "某公众号"
    assert report["status"] == "QUEUED"

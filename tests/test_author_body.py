"""作者作品正文（P0）：图文 CAPTION、公众号正文抓取任务与接口。"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.test_author_agent_routes import _pair
from xing.core.config import settings
from xing.db.session import SessionLocal, bind_rls
from xing.db.worker import privileged_worker_session
from xing.models.author import AuthorWork
from xing.services import author_body_service
from xing.viral.fetcher import FetchedViralLink, ViralLinkError
from xing.worker import queue, runner

API = "/api/v1"
ARTICLE_URL = "https://mp.weixin.qq.com/s/body-test-article"
BODY = "这是一段正文。" * 60  # > MIN_ARTICLE_CHARS


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-body-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _create_wechat_author(client: AsyncClient, ws: str) -> str:
    resp = await client.post(
        f"{API}/workspaces/{ws}/authors",
        json={
            "platform": "wechat_mp",
            "platform_author_id": "gh_test_body_001",
            "nickname": "测试公众号",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _insert_article_work(workspace: dict, author_id: str) -> str:
    async with SessionLocal() as session:
        await bind_rls(
            session, user_id=workspace["created_by"], workspace_id=workspace["id"]
        )
        work = AuthorWork(
            workspace_id=workspace["id"],
            author_id=author_id,
            platform="wechat_mp",
            platform_work_id="w-body-1",
            url=ARTICLE_URL,
            title="测试文章",
            description="",
            media_kind="article",
        )
        session.add(work)
        await session.commit()
        await session.refresh(work)
        return str(work.id)


def _fetched(body: str) -> FetchedViralLink:
    return FetchedViralLink(
        platform="wechat",
        source_url=ARTICLE_URL,
        final_url=ARTICLE_URL,
        title="测试文章",
        body=body,
    )


async def _run_once(workspace_id: str) -> bool:
    async with privileged_worker_session() as session:
        task = await queue.claim_one(session, worker_id="body-test", workspace_id=workspace_id)
        await session.commit()
    if task is None:
        return False
    outcome = await runner.run_task(task.id, worker_id="body-test")
    assert outcome.status in {"SUCCEEDED", "SKIPPED"}, outcome
    return True


def test_fill_caption_body_only_for_douyin_images() -> None:
    images = AuthorWork(
        platform="douyin", media_kind="images", description="图文文案", title="标题"
    )
    assert author_body_service.fill_caption_body(images) is True
    assert images.body_kind == "CAPTION"
    assert images.body_text == "图文文案"
    assert images.body_chars == 4
    assert images.body_source == "DESC"

    video = AuthorWork(platform="douyin", media_kind="video", description="视频文案")
    assert author_body_service.fill_caption_body(video) is False
    article = AuthorWork(platform="wechat_mp", media_kind="article", description="摘要")
    assert author_body_service.fill_caption_body(article) is False


async def test_wechat_article_body_fetch_flow(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = workspace["id"]
    author_id = await _create_wechat_author(client, ws)
    work_id = await _insert_article_work(workspace, author_id)

    async def fake_fetch(url: str, *, timeout: float = 12.0) -> FetchedViralLink:
        assert url == ARTICLE_URL
        return _fetched(BODY)

    monkeypatch.setattr(author_body_service, "fetch_viral_link", fake_fetch)

    queued = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work_id}/body/fetch"
    )
    assert queued.status_code == 200, queued.text
    assert queued.json()["queued"] is True
    assert queued.json()["task_id"]

    assert await _run_once(ws) is True

    body = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works/{work_id}/body")
    assert body.status_code == 200, body.text
    payload = body.json()
    assert payload["body_kind"] == "ARTICLE"
    assert payload["body_source"] == "WECHAT_HTML"
    assert payload["body_text"] == BODY
    assert payload["body_chars"] == len(BODY)
    assert payload["body_error"] is None
    assert payload["body_fetched_at"] is not None

    # 列表也带正文明细（不带正文文本）
    works = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works")
    item = works.json()["items"][0]
    assert item["body_kind"] == "ARTICLE"
    assert item["body_chars"] == len(BODY)

    # 已有正文：再排不再入队
    again = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work_id}/body/fetch"
    )
    assert again.json()["queued"] is False


async def test_article_body_fetch_failure_records_error(
    workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = workspace["id"]
    # 直接建作者 + 作品（不经 HTTP）：只需 work 有 url/platform/media_kind
    async with SessionLocal() as session:
        await bind_rls(session, user_id=workspace["created_by"], workspace_id=ws)
        from xing.models.author import TrackedAuthor

        author = TrackedAuthor(
            workspace_id=ws,
            platform="wechat_mp",
            platform_author_id="gh_test_body_002",
            nickname="测试号2",
        )
        session.add(author)
        await session.flush()
        work = AuthorWork(
            workspace_id=ws,
            author_id=author.id,
            platform="wechat_mp",
            platform_work_id="w-body-2",
            url=ARTICLE_URL,
            title="会失败的文章",
            description="",
            media_kind="article",
        )
        session.add(work)
        await session.commit()
        await session.refresh(work)
        work_id = work.id

    async def boom(url: str, *, timeout: float = 12.0) -> FetchedViralLink:
        raise ViralLinkError("抓不到", code="VIRAL_FETCH_FAILED")

    monkeypatch.setattr(author_body_service, "fetch_viral_link", boom)

    async with SessionLocal() as session:
        await bind_rls(session, user_id=workspace["created_by"], workspace_id=ws)
        work = await session.get(AuthorWork, work_id)
        assert work is not None
        result = await author_body_service.fetch_article_body(session, work=work)
        assert result == "FAILED:VIRAL_FETCH_FAILED"
        assert work.body_error == "FETCH_FAILED:VIRAL_FETCH_FAILED"
        assert work.body_text is None
        assert work.body_kind is None
        await session.commit()


async def test_author_sync_auto_enqueues_wechat_body_fetch(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """作者同步带回新的公众号文章 → 自动排 fetch_author_body 任务。"""
    ws = workspace["id"]
    device_id, token = await _pair(client, ws)
    account = await client.post(
        f"{API}/workspaces/{ws}/platform-accounts",
        json={
            "device_id": device_id,
            "platform": "WECHAT",
            "profile_key": "wechat-main",
            "display_name": "公众号主号",
        },
    )
    assert account.status_code == 201, account.text
    author_id = await _create_wechat_author(client, ws)
    headers = {"Authorization": f"Bearer {token}"}

    claim = await client.post(f"{API}/browser-agent/author-sync/claim", headers=headers)
    assert claim.status_code == 200, claim.text
    job = claim.json()
    assert job is not None
    done = await client.post(
        f"{API}/browser-agent/author-sync/{job['id']}/complete",
        headers=headers,
        json={
            "lease_id": job["lease_id"],
            "fencing_token": job["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [
                {
                    "work_id": "w-auto-1",
                    "url": ARTICLE_URL,
                    "title": "自动排正文的文章",
                    "description": "",
                    "media_kind": "article",
                }
            ],
            "has_more": False,
        },
    )
    assert done.status_code == 200, done.text

    tasks = await client.get(
        f"{API}/workspaces/{ws}/tasks", params={"task_type": "fetch_author_body"}
    )
    assert tasks.status_code == 200
    rows = tasks.json()
    assert len(rows) == 1
    assert rows[0]["input"]["work_id"]

    # 手动重抓（还没正文）应命中同一条任务（幂等）
    works = await client.get(f"{API}/workspaces/{ws}/authors/{author_id}/works")
    work_id = works.json()["items"][0]["id"]
    again = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work_id}/body/fetch"
    )
    assert again.status_code == 200
    assert again.json()["task_id"] == rows[0]["id"]

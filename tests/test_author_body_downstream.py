"""P2：正文进下游 —— 追爆款用全文、正文存进知识库。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.session import SessionLocal, bind_rls
from xing.models.author import AuthorWork, TrackedAuthor
from xing.services import viral_service

API = "/api/v1"
BODY = "这是一段作者作品正文，要被追爆款和知识库用上。" * 12


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-p2-{uuid4()}"})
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
            "platform_author_id": "gh_test_p2_001",
            "nickname": "测试公众号",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _insert_work(
    workspace: dict, author_id: str, *, body_text: str | None, work_id: str = "w-p2-1"
) -> str:
    async with SessionLocal() as session:
        await bind_rls(session, user_id=workspace["created_by"], workspace_id=workspace["id"])
        work = AuthorWork(
            workspace_id=workspace["id"],
            author_id=author_id,
            platform="wechat_mp",
            platform_work_id=work_id,
            url="https://mp.weixin.qq.com/s/p2-article",
            title="一篇带正文的文章",
            description="这只是摘要",
            media_kind="article",
            body_text=body_text,
            body_kind="ARTICLE" if body_text else None,
        )
        session.add(work)
        await session.commit()
        await session.refresh(work)
        return str(work.id)


async def test_viral_report_prefers_author_work_body_text(workspace: dict) -> None:
    """追爆款：有 body_text 时用它（不退回摘要，也不再去抓链接）。"""
    ws = UUID(workspace["id"])
    user_id = UUID(workspace["created_by"])
    async with SessionLocal() as session:
        await bind_rls(session, user_id=workspace["created_by"], workspace_id=workspace["id"])
        author = TrackedAuthor(
            workspace_id=workspace["id"],
            platform="wechat_mp",
            platform_author_id="gh_test_p2_002",
            nickname="测试号",
        )
        session.add(author)
        await session.flush()
        work = AuthorWork(
            workspace_id=workspace["id"],
            author_id=author.id,
            platform="wechat_mp",
            platform_work_id="w-p2-viral",
            url="https://mp.weixin.qq.com/s/p2-viral",
            title="带正文的文章",
            description="只有摘要的旧数据",
            media_kind="article",
            body_text=BODY,
            body_kind="ARTICLE",
        )
        session.add(work)
        await session.flush()
        report, _task_id = await viral_service.create_report_from_author_work(
            session,
            workspace_id=ws,
            user_id=user_id,
            author=author,
            work=work,
        )
        assert report.body == BODY
        assert report.media_kind == "TEXT"
        await session.commit()


async def test_work_body_can_be_saved_to_knowledge(client: AsyncClient, workspace: dict) -> None:
    ws = workspace["id"]
    author_id = await _create_wechat_author(client, ws)
    work_id = await _insert_work(workspace, author_id, body_text=BODY)

    resp = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work_id}/body/to-knowledge"
    )
    assert resp.status_code == 201, resp.text
    asset = resp.json()
    assert asset["filename"] == "一篇带正文的文章.md"
    assert asset["status"] == "PENDING"
    assert asset["size_bytes"] == len(BODY.encode("utf-8"))

    # 同一正文再存一次：sha256 去重，返回同一份资产
    again = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work_id}/body/to-knowledge"
    )
    assert again.status_code == 201, again.text
    assert again.json()["id"] == asset["id"]

    listing = await client.get(f"{API}/workspaces/{ws}/knowledge/assets")
    assert listing.status_code == 200
    assert any(row["id"] == asset["id"] for row in listing.json())


async def test_save_empty_body_to_knowledge_is_422(client: AsyncClient, workspace: dict) -> None:
    ws = workspace["id"]
    author_id = await _create_wechat_author(client, ws)
    work_id = await _insert_work(workspace, author_id, body_text=None, work_id="w-p2-empty")

    resp = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/works/{work_id}/body/to-knowledge"
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "AUTHOR_WORK_BODY_EMPTY"

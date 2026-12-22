"""P5：结构模板、发布登记与周复盘回流。"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.services import topic_knowledge_service

API = "/api/v1"


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def session(workspace: dict) -> AsyncSession:
    # 让 session 在 workspace 清理前先提交/关闭。
    async with privileged_worker_session() as instance:
        yield instance
        await instance.rollback()


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"retro-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": created["id"]}
        )
    await admin.dispose()


async def _seed_topic(session: AsyncSession, workspace_id: str) -> UUID:
    return await session.scalar(
        text(
            "insert into topics (workspace_id, title, status) "
            "values (:ws, '模板选题', 'CANDIDATE') returning id"
        ),
        {"ws": workspace_id},
    )


async def test_template_crud_and_context_pack(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/templates",
        json={
            "name": "反常识观点型",
            "template_kind": "OPENING",
            "skeleton": "现象：{scene}\n反常识：{claim}",
            "variables": ["scene", "claim"],
        },
    )
    assert created.status_code == 201, created.text
    template_id = created.json()["id"]

    listed = await client.get(f"{API}/workspaces/{workspace_id}/knowledge/templates")
    assert listed.status_code == 200, listed.text
    assert [item["name"] for item in listed.json()] == ["反常识观点型"]

    updated = await client.patch(
        f"{API}/workspaces/{workspace_id}/knowledge/templates/{template_id}",
        json={"skeleton": "场景：{scene}\n转折：{claim}"},
    )
    assert updated.status_code == 200, updated.text
    assert "转折" in updated.json()["skeleton"]

    used = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/templates/{template_id}/use"
    )
    assert used.status_code == 200, used.text
    assert used.json()["use_count"] == 1

    topic_id = await _seed_topic(session, workspace_id)
    pack = await topic_knowledge_service.context_pack(
        session,
        workspace_id=UUID(workspace_id),
        user_id=uuid4(),
        topic_id=topic_id,
    )
    assert pack["templates"][0]["name"] == "反常识观点型"
    assert pack["templates"][0]["use_count"] == 1
    # 释放读事务，否则 workspace 清理会在 DROP/删除时等锁。
    await session.rollback()


async def _content(client: AsyncClient, workspace_id: str, title: str, body: str) -> dict:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": title, "content_type": "ARTICLE", "body": body},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _publish(client: AsyncClient, workspace_id: str, content_id: str) -> dict:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish",
        json={
            "platform": "wechat",
            "publish_url": f"https://example.com/{content_id}",
            "published_at": "2026-12-10T10:00:00+08:00",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_publication_metrics_and_weekly_review(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    body_a = (
        "第一段：真正决定转化的是交付速度，而不是宣传口号。" * 4
        + "\n\n"
        + "第二段：所有内容都应该先回答读者下一步做什么。" * 4
    )
    body_b = (
        "第一段：职场写作的第一原则是让结论先出现。" * 4
        + "\n\n"
        + "第二段：案例比道理更容易被记住。" * 4
    )
    content_a = await _content(client, workspace_id, "案例拆解", body_a)
    content_b = await _content(client, workspace_id, "观点文", body_b)

    await session.execute(
        text(
                "update content_versions set metadata = cast(:m as jsonb) "
                "where content_id = :id and version_number = 1"
            ),
        {
            "m": '{"pillar_name":"AI 商业观察","template_kind":"CASE"}',
            "id": content_a["id"],
        },
    )
    await session.execute(
        text(
                "update content_versions set metadata = cast(:m as jsonb) "
                "where content_id = :id and version_number = 1"
            ),
        {
            "m": '{"pillar_name":"职场","template_kind":"OPINION"}',
            "id": content_b["id"],
        },
    )
    await session.commit()

    pub_a = await _publish(client, workspace_id, content_a["id"])
    pub_b = await _publish(client, workspace_id, content_b["id"])

    first = await client.post(
        f"{API}/workspaces/{workspace_id}/publications/{pub_a['id']}/metrics",
        json={
            "age_bucket": "24H",
            "views": 1000,
            "likes": 50,
            "comments": 10,
            "shares": 5,
            "saves": 20,
            "completion_rate": 0.62,
        },
    )
    assert first.status_code == 200, first.text
    second = await client.post(
        f"{API}/workspaces/{workspace_id}/publications/{pub_a['id']}/metrics",
        json={
            "age_bucket": "24H",
            "views": 1200,
            "likes": 60,
            "comments": 10,
            "shares": 5,
            "saves": 25,
            "completion_rate": 0.65,
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]

    await client.post(
        f"{API}/workspaces/{workspace_id}/publications/{pub_b['id']}/metrics",
        json={"age_bucket": "24H", "views": 900, "completion_rate": 0.31},
    )

    weekly = await client.post(
        f"{API}/workspaces/{workspace_id}/digests/weekly",
        json={"day": "2026-12-07", "timezone": "Asia/Shanghai"},
    )
    assert weekly.status_code == 200, weekly.text
    digest = weekly.json()
    assert digest["period"] == "WEEK"
    assert "本周发布与表现" in digest["summary_md"]
    assert "可复用段落候选" in digest["summary_md"]
    assert any("INBOX" in item for item in digest["open_loops"])

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as check:
        retro = (
            await check.execute(
                text(
                    "select evidence_quote from knowledge_items "
                    "where workspace_id = :ws and origin = 'RETRO'"
                ),
                {"ws": workspace_id},
            )
        ).all()
        snapshot_count = await check.scalar(
            text(
                "select count(*) from performance_snapshots "
                "where publication_id = :id and age_bucket = '24H'"
            ),
            {"id": pub_a["id"]},
        )
    await admin.dispose()

    assert snapshot_count == 1
    assert retro
    assert all(row.evidence_quote for row in retro)

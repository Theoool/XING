"""今天工作台聚合接口：一次返回作品、选题与线索。"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.session import SessionLocal
from xing.db.worker import privileged_worker_session
from xing.models.core import User
from xing.models.editorial import EditorialRun
from xing.models.topic import Topic
from xing.schemas.lead import LeadOut
from xing.services import lead_service

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"today-{uuid4().hex[:8]}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.begin() as conn:
            await conn.execute(
                text("delete from workspaces where id = :id"), {"id": UUID(created["id"])}
            )
    finally:
        await admin.dispose()


async def test_today_aggregates_works_topics_and_leads_in_one_response(
    client: AsyncClient,
    workspace: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = UUID(workspace["id"])
    me = await client.get(f"{API}/auth/me")
    assert me.status_code == 200, me.text
    user_id = UUID(me.json()["user"]["id"])

    async with privileged_worker_session() as session:
        topic = Topic(
            workspace_id=workspace_id,
            title="为什么团队需要可撤销的 AI 审批",
            description="今天等待判断的候选",
            status="CANDIDATE",
        )
        session.add(topic)
        await session.flush()
        session.add(
            EditorialRun(
                workspace_id=workspace_id,
                origin="TOPIC",
                stage="draft",
                status="RUNNING",
                topic_id=topic.id,
                state={"reason": "正在写作：先补一个可撤销性的案例", "task_ids": []},
                created_by=user_id,
            )
        )
        await session.commit()
        topic_id = topic.id

    lead = LeadOut(
        event_id=uuid4(),
        title="监管新规落地，AI 审批责任边界被重新讨论",
        url="https://example.test/lead",
        summary="一条热点线索",
        source_names=["热榜"],
        source_count=1,
        published_at=datetime.now(UTC),
        heat=0.82,
        social=0.5,
    )

    async def fake_leads_out(*args, **kwargs):
        return [lead]

    monkeypatch.setattr(lead_service, "list_leads_out", fake_leads_out)

    response = await client.get(f"{API}/workspaces/{workspace['id']}/today")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"generated_at", "works", "topics", "leads"}
    assert body["leads"] == [lead.model_dump(mode="json")]

    assert len(body["topics"]) == 1
    assert body["topics"][0]["id"] == str(topic_id)

    assert len(body["works"]) == 1
    work = body["works"][0]
    assert work["topic_id"] == str(topic_id)
    assert work["title"] == "为什么团队需要可撤销的 AI 审批"
    assert work["stage"] == "draft"
    assert work["stage_label"] == "写作"
    assert work["status"] == "RUNNING"
    assert work["progress"] == 0.42
    assert work["next_label"] == "查看写作"
    assert work["reason"] == "正在写作：先补一个可撤销性的案例"


async def test_today_is_tenant_scoped_and_rejects_non_members(
    client: AsyncClient, workspace: dict, auth_headers
) -> None:
    other = await client.post(f"{API}/workspaces", json={"name": f"today-other-{uuid4().hex[:8]}"})
    assert other.status_code == 201, other.text

    async with privileged_worker_session() as session:
        session.add(
            Topic(
                workspace_id=UUID(other.json()["id"]),
                title="另一个租户的选题",
                status="CANDIDATE",
            )
        )
        await session.commit()

    response = await client.get(f"{API}/workspaces/{workspace['id']}/today")
    assert response.status_code == 200, response.text
    assert all(item["title"] != "另一个租户的选题" for item in response.json()["topics"])

    async with SessionLocal() as session:
        user = User(email=f"today-outsider-{uuid4().hex}@x.test", display_name="Outsider")
        session.add(user)
        await session.commit()
        await session.refresh(user)
        outsider_id = user.id
    outsider = await auth_headers(outsider_id)
    denied = await client.get(
        f"{API}/workspaces/{workspace['id']}/today", headers=outsider
    )
    assert denied.status_code == 404, denied.text

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.begin() as conn:
            await conn.execute(
                text("delete from workspaces where id = :id"),
                {"id": UUID(other.json()["id"])},
            )
            await conn.execute(text("delete from users where id = :id"), {"id": outsider_id})
    finally:
        await admin.dispose()

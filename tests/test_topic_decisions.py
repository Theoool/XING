"""选题通过/放弃的审计反馈。

重点覆盖放弃：没有 ACTIVE 战略也必须能放弃；原因要能从新端点读回，
并且 decision_traces 与 activity 都要留下记录。
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.session import SessionLocal, bind_rls
from xing.models.topic import Topic

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-topic-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    try:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
        await admin.dispose()
    except Exception:
        pass


async def _insert_topic(workspace: dict, title: str) -> str:
    async with SessionLocal() as db:
        await bind_rls(db, user_id=workspace["created_by"], workspace_id=workspace["id"])
        topic = Topic(
            workspace_id=workspace["id"],
            title=title,
            description="用于测试放弃反馈",
            status="CANDIDATE",
            trend_score=0.5,
            relevance_score=0.6,
            potential_score=0.7,
            risk_score=0.2,
        )
        db.add(topic)
        await db.commit()
        await db.refresh(topic)
        return str(topic.id)


async def test_reject_without_active_strategy_records_feedback(
    client: AsyncClient, workspace: dict
) -> None:
    topic_id = await _insert_topic(workspace, "没有战略也应该能放弃")

    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/topics/{topic_id}/reject",
        json={"reason": "和当前账号定位不一致"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "REJECTED"

    decision_response = await client.get(
        f"{API}/workspaces/{workspace['id']}/topics/{topic_id}/decision"
    )
    assert decision_response.status_code == 200, decision_response.text
    decision = decision_response.json()
    assert decision["status"] == "REJECTED"
    assert decision["rationale"] == "和当前账号定位不一致"
    assert decision["strategy_version_id"] is None
    assert len(decision["traces"]) == 1
    assert decision["traces"][0]["trace_type"] == "RULE"
    assert decision["traces"][0]["data"]["reason"] == "和当前账号定位不一致"

    activity = await client.get(f"{API}/workspaces/{workspace['id']}/activity?limit=100")
    assert activity.status_code == 200, activity.text
    assert any(row["event_type"] == "topic.rejected" for row in activity.json())

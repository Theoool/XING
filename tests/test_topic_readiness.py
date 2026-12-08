"""就绪度端点：把「能不能选定、还差什么」变成一个可断言的事实。

这里不验证模型，只验证三件事：

1. 热点候选（只有标题+摘要）一定不可选，且缺口报的是 ``brief`` 本身；
2. 同一个判断在 ``/readiness`` 与 ``/chain`` 上给出同一答案 —— 这两处一旦分叉，
   界面就会出现「按钮亮了、接口 409」；
3. 不存在的选题是 404，而不是一个 can_select=false 的假答案。
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings


@pytest.fixture
async def isolated_workspace(client):
    created = await client.post("/api/v1/workspaces", json={"name": f"ready-{uuid4()}"})
    assert created.status_code == 201, created.text
    workspace_id = created.json()["id"]
    # recommend 要按战略关键词算相关性，没有生效战略会直接 409。
    # 这里只需要它的存在，内容与用例无关。
    strategy = await client.post(
        f"/api/v1/workspaces/{workspace_id}/strategies",
        json={
            "name": "就绪度用战略",
            "strategy_config": {
                "positioning": "面向内容团队的 AI 观察",
                "content_directions": ["AI", "审核"],
                "target_audience": ["内容团队"],
            },
        },
    )
    assert strategy.status_code == 201, strategy.text
    activated = await client.post(
        f"/api/v1/workspaces/{workspace_id}/strategies/{strategy.json()['id']}/activate"
    )
    assert activated.status_code == 200, activated.text
    yield workspace_id
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": workspace_id})
    await admin.dispose()


async def _hotspot_candidate(client, workspace_id: str) -> dict:
    base = f"/api/v1/workspaces/{workspace_id}"
    event = await client.post(
        f"{base}/events/ingest",
        json={
            "source_type": "NEWS",
            "external_id": f"ready-{uuid4().hex}",
            "title": "企业把 AI 审核写进流程之后，反而多了一道人工复核",
            "summary": "多家公司披露，自动审核上线后人工复核量上升。",
            "url": "https://example.com/ready",
            "source_published_at": datetime.now(UTC).isoformat(),
        },
    )
    assert event.status_code == 201, event.text

    recommended = await client.post(f"{base}/topics/recommend", json={})
    assert recommended.status_code == 200, recommended.text
    rows = recommended.json()
    assert rows, "推荐至少要产出一条候选，否则这个用例什么也没验证"
    return rows[0]


async def test_hotspot_candidate_is_not_selectable_and_says_why(client, isolated_workspace):
    topic = await _hotspot_candidate(client, isolated_workspace)
    base = f"/api/v1/workspaces/{isolated_workspace}/topics/{topic['id']}"

    ready = await client.get(f"{base}/readiness")
    assert ready.status_code == 200, ready.text
    body = ready.json()

    assert body["can_select"] is False
    assert body["reason"] == "OPINION_PENDING"
    # 缺口必须报到 brief 这一层：一条只有标题的候选，缺的是整份调研，
    # 不是「缺一个 thesis」——后者会让人以为补一句话就能选。
    assert "brief" in body["missing"]
    assert body["stage"] is None
    assert body["evidence_count"] == 0
    assert body["missing_details"], "缺口没有文案，界面只能显示 reason code"

    chain = await client.get(f"{base}/chain")
    assert chain.status_code == 200, chain.text
    assert chain.json()["can_select"] is body["can_select"]
    assert chain.json()["select_blocked_reason"] == body["reason"]


async def test_readiness_404_for_unknown_topic(client, isolated_workspace):
    missing = await client.get(
        f"/api/v1/workspaces/{isolated_workspace}/topics/{uuid4()}/readiness"
    )
    assert missing.status_code == 404

"""Hot-topic ranking contracts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.db.worker import WorkerSession
from xing.models.asset import ContentChunk
from xing.models.event import ExternalEvent
from xing.models.task import Task
from xing.worker.context import TaskContext
from xing.worker.handlers import get_handler


@pytest.fixture
async def isolated_workspace(client):
    """热点用例必须跑在干净的工作区里。

    ``list_hot_topics`` 是「取最近 limit×3 条事件 → 按分排序 → 截断到 limit」。
    开发工作区是共享且持久的，攒到几千条事件之后，30 天前那条的 freshness
    只有 0.014，必然被别人的数据挤出前 100 —— 用例于是失败在「找不到条目」，
    而它真正想验证的「衰减是否生效」根本没被执行到。
    """
    created = await client.post(f"/api/v1/workspaces", json={"name": f"hot-{uuid4()}"})
    assert created.status_code == 201, created.text
    workspace_id = created.json()["id"]
    yield workspace_id
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": workspace_id}
        )
    await admin.dispose()


async def test_hot_topics_require_asset_intersection_and_decay(client, isolated_workspace):
    base = f"/api/v1/workspaces/{isolated_workspace}"

    content = await client.post(
        f"{base}/contents",
        json={"title": "签字权的真空", "body": "签字是责任转嫁，不是技术判断。"},
    )
    assert content.status_code == 201, content.text

    now = datetime.now(UTC)
    recent = await client.post(
        f"{base}/events/ingest",
        json={
            "source_type": "NEWS",
            "external_id": f"hot-recent-{uuid4().hex}",
            "title": "签字权为什么变成责任转嫁",
            "summary": "团队签字流程引发责任讨论。",
            "url": "https://example.com/recent",
            "source_published_at": now.isoformat(),
        },
    )
    assert recent.status_code == 201, recent.text
    old = await client.post(
        f"{base}/events/ingest",
        json={
            "source_type": "NEWS",
            "external_id": f"hot-old-{uuid4().hex}",
            "title": "签字权为什么变成责任转嫁",
            "summary": "团队签字流程引发责任讨论。",
            "url": "https://example.com/old",
            "source_published_at": (now - timedelta(days=30)).isoformat(),
        },
    )
    assert old.status_code == 201, old.text
    unrelated = await client.post(
        f"{base}/events/ingest",
        json={
            "source_type": "NEWS",
            "external_id": f"hot-unrelated-{uuid4().hex}",
            "title": "量子计算新突破",
            "summary": "量子比特数量提升。",
            "url": "https://example.com/quantum",
            "source_published_at": now.isoformat(),
        },
    )
    assert unrelated.status_code == 201, unrelated.text

    response = await client.get(f"{base}/hot-topics?limit=100")
    assert response.status_code == 200, response.text
    items = response.json()
    matching = [item for item in items if "签字" in item["title"]]
    assert matching
    recent_item = next(item for item in matching if item["url"].endswith("recent"))
    old_item = next(item for item in matching if item["url"].endswith("old"))
    assert recent_item["suitable"] is True
    assert recent_item["asset_match_score"] > 0
    assert recent_item["matched_asset_ids"]
    assert recent_item["freshness_score"] > old_item["freshness_score"]
    unrelated_item = next(item for item in items if "量子" in item["title"])
    assert unrelated_item["suitable"] is False
    assert unrelated_item["matched_asset_ids"] == []


async def test_reindex_command_only_indexes_one_asset(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    created = await client.post(
        f"{base}/contents",
        json={"title": "只重索这篇", "body": "这是一段用于单篇重索引的正文。"},
    )
    assert created.status_code == 201, created.text
    content_id = created.json()["id"]

    queued = await client.post(f"{base}/assets/{content_id}/reindex")
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
    fn = get_handler("reindex_content")
    assert fn is not None
    result = await fn(TaskContext.from_task(task))
    assert result["content_id"] == content_id
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    async with WorkerSession() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(ContentChunk)
            .where(ContentChunk.content_id == UUID(content_id))
        )
    assert count and count > 0


async def test_event_ingest_drops_full_text_payload(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    external_id = f"raw-{uuid4().hex}"
    response = await client.post(
        f"{base}/events/ingest",
        json={
            "source_type": "NEWS",
            "external_id": external_id,
            "title": "标题",
            "summary": "摘要",
            "url": "https://example.com/raw",
            "raw_payload": {"body": "不应入库的全文", "source": "示例"},
        },
    )
    assert response.status_code == 201, response.text
    async with WorkerSession() as session:
        event = await session.scalar(
            select(ExternalEvent).where(ExternalEvent.external_id == external_id)
        )
    assert event is not None
    assert "body" not in (event.raw_payload or {})
    assert (event.raw_payload or {}).get("source") == "示例"

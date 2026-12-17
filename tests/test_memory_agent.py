"""Memory kernel + agent loop integration tests."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"agent-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def test_activity_today_and_agent_status(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/conversations", json={}
    )
    assert created.status_code == 201, created.text
    conversation_id = created.json()["id"]

    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages",
        json={"content": "我今天做了什么？"},
    )
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["intent"] == "STATUS"
    assert body["assistant_message"]["content"]
    assert body["run_id"]

    run = await client.get(f"{API}/workspaces/{workspace_id}/agent/runs/{body['run_id']}")
    assert run.status_code == 200, run.text
    assert run.json()["status"] == "SUCCEEDED"

    today = await client.get(f"{API}/workspaces/{workspace_id}/activity/today")
    assert today.status_code == 200, today.text
    assert today.json()["event_count"] >= 1


async def test_memory_crud_supersede_and_recall(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/memories",
        json={
            "scope": "USER",
            "kind": "PREFERENCE",
            "title": "写作语气",
            "content": "写作语气要直接，不要客套",
            "importance": 4,
            "confidence": 0.9,
        },
    )
    assert created.status_code == 201, created.text
    memory_id = created.json()["id"]
    assert created.json()["status"] == "ACTIVE"

    listed = await client.get(f"{API}/workspaces/{workspace_id}/memories")
    assert listed.status_code == 200, listed.text
    assert any(item["id"] == memory_id for item in listed.json())

    search = await client.post(
        f"{API}/workspaces/{workspace_id}/memories/search",
        json={"query": "语气", "limit": 5},
    )
    assert search.status_code == 200, search.text
    assert any(hit["memory"]["id"] == memory_id for hit in search.json())

    updated = await client.patch(
        f"{API}/workspaces/{workspace_id}/memories/{memory_id}",
        json={"content": "写作语气要直接，不绕弯子"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["id"] != memory_id

    active = await client.get(
        f"{API}/workspaces/{workspace_id}/memories", params={"status": "ACTIVE"}
    )
    active_ids = {item["id"] for item in active.json()}
    assert updated.json()["id"] in active_ids
    assert memory_id not in active_ids

    new_id = updated.json()["id"]
    deleted = await client.delete(f"{API}/workspaces/{workspace_id}/memories/{new_id}")
    assert deleted.status_code == 204, deleted.text


async def test_digest_rebuild(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    conversation = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/conversations", json={}
    )
    conversation_id = conversation.json()["id"]
    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages",
        json={"content": "今天进度怎么样？"},
    )
    assert sent.status_code == 200, sent.text

    rebuilt = await client.post(
        f"{API}/workspaces/{workspace_id}/digests/rebuild", json={}
    )
    assert rebuilt.status_code == 200, rebuilt.text
    body = rebuilt.json()
    assert body["event_count"] >= 1
    assert body["summary_md"]

    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    fetched = await client.get(f"{API}/workspaces/{workspace_id}/digests/{today}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["id"] == body["id"]


async def test_agent_act_creates_task(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    conversation = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/conversations", json={}
    )
    conversation_id = conversation.json()["id"]

    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages",
        json={"content": "写一篇关于内容资产的文章", "mode": "act"},
    )
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["intent"] == "CREATE"
    assert "已创建任务" in body["assistant_message"]["content"]

    tasks = await client.get(
        f"{API}/workspaces/{workspace_id}/tasks",
        params={"task_type": "plan_content", "limit": 10},
    )
    assert tasks.status_code == 200, tasks.text
    assert any(task["task_type"] == "plan_content" for task in tasks.json())



async def test_context_compiler_budget(client: AsyncClient, workspace: dict) -> None:
    from uuid import UUID

    from xing.core.dev_identity import ensure_dev_identity
    from xing.db.session import SessionLocal, bind_rls
    from xing.services import context_service

    identity = await ensure_dev_identity()
    assert identity is not None
    async with SessionLocal() as session:
        await bind_rls(
            session,
            user_id=identity.user_id,
            workspace_id=UUID(workspace["id"]),
        )
        bundle = await context_service.compile(
            session,
            workspace_id=UUID(workspace["id"]),
            user_id=identity.user_id,
            conversation_id=None,
            query="今天做了什么",
            intent="STATUS",
            budget=1200,
        )
    assert bundle.sections[0].name == "rules"
    assert bundle.total_tokens <= 1200


async def test_digest_and_memory_worker_handlers(client: AsyncClient, workspace: dict) -> None:
    from uuid import UUID, uuid4

    from xing.core.dev_identity import ensure_dev_identity
    from xing.db.session import SessionLocal, bind_rls
    from xing.digest.handler import build_daily_digest
    from xing.memory.handler import extract_memories
    from xing.services import activity_service
    from xing.worker.context import TaskContext

    identity = await ensure_dev_identity()
    assert identity is not None
    workspace_id = UUID(workspace["id"])
    tz = ZoneInfo("Asia/Shanghai")
    today = datetime.now(tz).date()

    async with SessionLocal() as session:
        await bind_rls(session, user_id=identity.user_id, workspace_id=workspace_id)
        await activity_service.record(
            session,
            workspace_id=workspace_id,
            actor_id=identity.user_id,
            source="DECISION",
            event_type="decision.approved",
            importance=4,
            entity_type="decision",
            entity_id=uuid4(),
            payload={"decision_type": "CONTENT_DIRECTION", "selected_option": "做深度案例"},
            dedupe_key=f"test-decision-{uuid4()}",
        )
        await session.commit()

    digest_ctx = TaskContext(
        id=uuid4(),
        workspace_id=workspace_id,
        task_type="build_daily_digest",
        retry_count=0,
        max_retries=3,
        input={"user_id": str(identity.user_id), "day": today.isoformat()},
    )
    digest_out = await build_daily_digest(digest_ctx)
    assert digest_out["event_count"] >= 1

    memory_ctx = TaskContext(
        id=uuid4(),
        workspace_id=workspace_id,
        task_type="extract_memories",
        retry_count=0,
        max_retries=3,
        input={"user_id": str(identity.user_id), "day": today.isoformat()},
    )
    memory_out = await extract_memories(memory_ctx)
    assert memory_out["written"] >= 1

    memories = await client.get(
        f"{API}/workspaces/{workspace['id']}/memories", params={"kind": "DECISION"}
    )
    assert memories.status_code == 200, memories.text
    assert any(item["kind"] == "DECISION" for item in memories.json())



async def test_memory_graph_projection(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/memories",
        json={
            "scope": "USER",
            "kind": "PREFERENCE",
            "title": "视觉风格",
            "content": "偏好极简、留白多的视觉风格",
            "entities": [{"type": "STYLE", "name": "极简"}],
            "importance": 4,
        },
    )
    assert created.status_code == 201, created.text

    graph = await client.get(f"{API}/workspaces/{workspace_id}/memories/graph")
    assert graph.status_code == 200, graph.text
    body = graph.json()
    assert any(node["type"] == "MEMORY" for node in body["nodes"])
    assert any(node["type"] == "ENTITY" for node in body["nodes"])
    assert any(edge["type"] == "MENTIONS" for edge in body["edges"])



async def test_agent_sse_stream(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    conversation = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/conversations", json={}
    )
    conversation_id = conversation.json()["id"]

    chunks: list[str] = []
    async with client.stream(
        "POST",
        f"{API}/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages/stream",
        json={"content": "我今天做了什么？"},
    ) as response:
        assert response.status_code == 200, await response.aread()
        async for chunk in response.aiter_text():
            chunks.append(chunk)
    body = "".join(chunks)
    assert '"type": "intent"' in body
    assert '"type": "tool"' in body
    assert '"type": "answer"' in body
    assert '"type": "done"' in body

    import json

    events = [
        json.loads(line[6:])
        for line in body.splitlines()
        if line.startswith("data: ")
    ]
    types = [event["type"] for event in events]
    assert "delta" in types, "最终回答必须逐段下发，而不是只给一个整包 answer"
    assert types.index("delta") < types.index("answer")
    streamed = "".join(event["text"] for event in events if event["type"] == "delta")
    answer = next(event["text"] for event in events if event["type"] == "answer")
    assert streamed == answer

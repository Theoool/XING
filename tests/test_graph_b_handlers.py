"""B 泳道 handler 切流的端到端冒烟：真实 DB + stub 模型。"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.db.worker import WorkerSession
from xing.models.activity import ActivityEvent
from xing.models.runtime import AgentRun, LlmCall
from xing.models.task import Task
from xing.models.topic import Topic, TopicStatus
from xing.worker.context import TaskContext
from xing.worker.handlers import get_handler

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"graph-b-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def test_generate_titles_langgraph_handler_writes_run_and_ledger(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = await ensure_dev_identity()
    assert identity is not None
    workspace_id = UUID(workspace["id"])
    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents",
        json={
            "title": "原标题",
            "body": "这是一篇关于执行底座的文章。" * 80,
            "content_type": "ARTICLE",
        },
    )
    assert created.status_code == 201, created.text
    content_id = UUID(created.json()["id"])

    monkeypatch.setitem(settings.agent_backend, "generate_titles", "langgraph")
    fn = get_handler("generate_titles")
    assert fn is not None
    task_id = uuid4()
    async with WorkerSession() as session:
        session.add(
            Task(
                id=task_id,
                workspace_id=workspace_id,
                task_type="generate_titles",
                input={"content_id": str(content_id), "brief": "测试"},
                created_by=identity.user_id,
            )
        )
        await session.commit()
    ctx = TaskContext(
        id=task_id,
        workspace_id=workspace_id,
        task_type="generate_titles",
        input={"content_id": str(content_id), "brief": "测试"},
        retry_count=0,
        max_retries=3,
        created_by=identity.user_id,
    )
    output = await fn(ctx)
    assert output["degraded"] is False
    assert output["recommended_title"]

    async with WorkerSession() as session:
        runs = list(
            (await session.execute(select(AgentRun).where(AgentRun.workspace_id == workspace_id)))
            .scalars()
            .all()
        )
        assert len(runs) == 1 and runs[0].agent_name == "title_editor"
        assert runs[0].status == "SUCCEEDED"
        calls = list(
            (await session.execute(select(LlmCall).where(LlmCall.run_id == runs[0].id)))
            .scalars()
            .all()
        )
        assert len(calls) == 1
        assert calls[0].prompt_id == "xing/title-editor"
        assert calls[0].output_mode == "json_schema"


async def test_expander_langgraph_handler_with_stub_search(
    workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = await ensure_dev_identity()
    assert identity is not None
    workspace_id = UUID(workspace["id"])
    task_id = uuid4()
    payload = {"seed_type": "direction", "direction": "AI 审批", "count": 3}
    async with WorkerSession() as session:
        session.add(
            Task(
                id=task_id,
                workspace_id=workspace_id,
                task_type="expand_topics",
                input=payload,
                created_by=identity.user_id,
            )
        )
        await session.commit()

    monkeypatch.setitem(settings.agent_backend, "expand_topics", "langgraph")
    fn = get_handler("expand_topics")
    assert fn is not None
    output = await fn(
        TaskContext(
            id=task_id,
            workspace_id=workspace_id,
            task_type="expand_topics",
            input=payload,
            retry_count=0,
            max_retries=3,
            created_by=identity.user_id,
        )
    )
    assert output["count"] >= 1
    assert output["stance_count"] >= 1
    assert output["opinion_task_id"]


async def test_deepener_langgraph_handler_with_stub_search(
    workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = await ensure_dev_identity()
    assert identity is not None
    workspace_id = UUID(workspace["id"])
    async with WorkerSession() as session:
        topic = Topic(
            workspace_id=workspace_id,
            title="测试选题",
            status=TopicStatus.CANDIDATE,
            brief={"angle": "执行", "audience": "负责人"},
        )
        session.add(topic)
        await session.flush()
        topic_id = topic.id
        await session.commit()

    task_id = uuid4()
    payload = {"topic_id": str(topic_id)}
    async with WorkerSession() as session:
        session.add(
            Task(
                id=task_id,
                workspace_id=workspace_id,
                task_type="deepen_topic",
                input=payload,
                created_by=identity.user_id,
            )
        )
        await session.commit()

    monkeypatch.setitem(settings.agent_backend, "deepen_topic", "langgraph")
    fn = get_handler("deepen_topic")
    assert fn is not None
    output = await fn(
        TaskContext(
            id=task_id,
            workspace_id=workspace_id,
            task_type="deepen_topic",
            input=payload,
            retry_count=0,
            max_retries=3,
            created_by=identity.user_id,
        )
    )
    assert output["stage"] == "DEEPENED"
    assert output["evidence_count"] >= 1
    assert output["write_task_id"]


async def test_digest_and_memory_graph_handlers(
    workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = await ensure_dev_identity()
    assert identity is not None
    workspace_id = UUID(workspace["id"])
    day = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    async with WorkerSession() as session:
        session.add(
            ActivityEvent(
                workspace_id=workspace_id,
                actor_id=identity.user_id,
                source="GRAPH_TEST",
                event_type="task.completed",
                importance=4,
                occurred_at=datetime.now(UTC),
                payload={"title": "完成一项工作"},
                dedupe_key=f"graph-b-{uuid4()}",
            )
        )
        await session.commit()

    monkeypatch.setitem(settings.agent_backend, "build_daily_digest", "langgraph")
    digest_task_id = uuid4()
    digest_input = {
        "user_id": str(identity.user_id),
        "day": day.isoformat(),
        "timezone": "Asia/Shanghai",
    }
    async with WorkerSession() as session:
        session.add(
            Task(
                id=digest_task_id,
                workspace_id=workspace_id,
                task_type="build_daily_digest",
                input=digest_input,
                created_by=identity.user_id,
            )
        )
        await session.commit()
    digest_fn = get_handler("build_daily_digest")
    assert digest_fn is not None
    digest_out = await digest_fn(
        TaskContext(
            id=digest_task_id,
            workspace_id=workspace_id,
            task_type="build_daily_digest",
            input=digest_input,
            retry_count=0,
            max_retries=3,
            created_by=identity.user_id,
        )
    )
    assert digest_out["digest_id"]
    assert digest_out["event_count"] >= 1

    monkeypatch.setitem(settings.agent_backend, "extract_memories", "langgraph")
    memory_task_id = uuid4()
    memory_input = {
        "user_id": str(identity.user_id),
        "day": day.isoformat(),
        "timezone": "Asia/Shanghai",
    }
    async with WorkerSession() as session:
        session.add(
            Task(
                id=memory_task_id,
                workspace_id=workspace_id,
                task_type="extract_memories",
                input=memory_input,
                created_by=identity.user_id,
            )
        )
        await session.commit()
    memory_fn = get_handler("extract_memories")
    assert memory_fn is not None
    memory_out = await memory_fn(
        TaskContext(
            id=memory_task_id,
            workspace_id=workspace_id,
            task_type="extract_memories",
            input=memory_input,
            retry_count=0,
            max_retries=3,
            created_by=identity.user_id,
        )
    )
    assert memory_out["written"] >= 1


async def test_extract_atoms_langgraph_handler(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = await ensure_dev_identity()
    assert identity is not None
    workspace_id = UUID(workspace["id"])
    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents",
        json={
            "title": "原子提取",
            "body": "stubxx 是一段可以抽取的原文，后面还有更多上下文。" * 10,
            "content_type": "ARTICLE",
        },
    )
    assert created.status_code == 201, created.text
    content_id = UUID(created.json()["id"])
    task_id = uuid4()
    payload = {"content_id": str(content_id)}
    async with WorkerSession() as session:
        session.add(
            Task(
                id=task_id,
                workspace_id=workspace_id,
                task_type="extract_atoms",
                input=payload,
                created_by=identity.user_id,
            )
        )
        await session.commit()
    monkeypatch.setitem(settings.agent_backend, "extract_atoms", "langgraph")
    fn = get_handler("extract_atoms")
    assert fn is not None
    out = await fn(
        TaskContext(
            id=task_id,
            workspace_id=workspace_id,
            task_type="extract_atoms",
            input=payload,
            retry_count=0,
            max_retries=3,
            created_by=identity.user_id,
        )
    )
    assert out["count"] >= 1

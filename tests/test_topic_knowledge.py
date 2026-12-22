"""P2 连接层：topic_knowledge + topic.context + usage_events。

这里测的是四件会让「知识库能回答这条该不该用」失效的事：

1. 关系能写、能反查、能按关系分组；
2. 证据包把「缺什么」说出来，而不是假装证据齐全；
3. 预算真的生效，裁剪了要显式承认；
4. 人确认 / 否掉写进事件，重复提交不重复记。
"""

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
from xing.graphs.tools import AgentToolContext, execute_tool
from xing.models.runtime import AgentRun
from xing.schemas.knowledge import (
    TopicKnowledgeCreate,
    TopicKnowledgeUpdate,
)
from xing.services import topic_knowledge_service

API = "/api/v1"


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def session(workspace: dict) -> AsyncSession:
    # 依赖 workspace 让 teardown 顺序变成 session 先提交/关闭、workspace 再清理。
    async with privileged_worker_session() as instance:
        yield instance


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"link-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        # tool_calls.run_id 是 RESTRICT，先清审计再清 run。
        for table in ("tool_calls", "agent_runs"):
            await conn.execute(
                text(f"delete from {table} where workspace_id = :id"), {"id": created["id"]}
            )
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": created["id"]}
        )
    await admin.dispose()


async def _seed_topic(session: AsyncSession, workspace_id: str, *, title: str = "定价") -> UUID:
    topic_id = await session.scalar(
        text(
            "insert into topics (workspace_id, title, status) "
            "values (:ws, :title, 'CANDIDATE') returning id"
        ),
        {"ws": workspace_id, "title": title},
    )
    await session.commit()
    return topic_id


async def _seed_item(
    session: AsyncSession,
    workspace_id: str,
    *,
    body: str = "定价不是成本加成。",
    quote: str | None = None,
    kind: str = "KNOWLEDGE",
    library: str = "MATERIAL",
    source_grade: str | None = None,
) -> UUID:
    asset_id = await session.scalar(
        text(
            "insert into knowledge_assets "
            "(workspace_id, filename, mime, size_bytes, sha256, storage_key, status) "
            "values (:ws, :name, 'text/markdown', 100, :sha, :key, 'READY') returning id"
        ),
        {
            "ws": workspace_id,
            "name": f"{uuid4()}.md",
            "sha": uuid4().hex,
            "key": f"test/{uuid4()}.md",
        },
    )
    item_id = await session.scalar(
        text(
            "insert into knowledge_items "
            "(workspace_id, asset_id, kind, body, library, source_grade, evidence_quote) "
            "values (:ws, :asset, :kind, :body, :library, :grade, :quote) returning id"
        ),
        {
            "ws": workspace_id,
            "asset": asset_id,
            "kind": kind,
            "body": body,
            "library": library,
            "grade": source_grade,
            "quote": quote,
        },
    )
    await session.commit()
    return item_id


async def _seed_run(session: AsyncSession, workspace_id: str) -> UUID:
    run = AgentRun(
        workspace_id=UUID(workspace_id),
        agent_name="orchestrator",
        goal="组装选题证据包",
    )
    session.add(run)
    await session.commit()
    return run.id


async def _event_count(session: AsyncSession, workspace_id: str, item_id: UUID) -> int:
    return int(
        await session.scalar(
            text(
                "select count(*) from knowledge_usage_events "
                "where workspace_id = :ws and item_id = :item"
            ),
            {"ws": workspace_id, "item": item_id},
        )
    )


async def test_link_groups_evidence_and_reports_gaps(
    session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    topic_id = await _seed_topic(session, workspace_id)
    long_quote = "一手资料里关于定价的长句。" * 30
    support = await _seed_item(
        session, workspace_id, quote=long_quote, source_grade="PRIMARY"
    )
    context = await _seed_item(
        session, workspace_id, body="行业背景：渠道成本在上升。", source_grade="AUTHORITY"
    )
    contrast = await _seed_item(
        session, workspace_id, body="反方认为涨价会丢失份额。", source_grade="MEDIA"
    )

    for item_id, relation in (
        (support, "SUPPORTS"),
        (context, "CONTEXT"),
        (contrast, "CONTRASTS"),
    ):
        await topic_knowledge_service.link(
            session,
            workspace_id=UUID(workspace_id),
            topic_id=topic_id,
            payload=TopicKnowledgeCreate(item_id=item_id, relation=relation),
            created_by=uuid4(),
        )

    pack = await topic_knowledge_service.context_pack(
        session,
        workspace_id=UUID(workspace_id),
        user_id=uuid4(),
        topic_id=topic_id,
    )

    assert pack["topic"]["title"] == "定价"
    assert len(pack["evidence"]) == 2
    assert len(pack["contrasts"]) == 1
    assert pack["contrasts"][0]["item_id"] == str(contrast)
    # body 永不进证据包；quote 截到 240 字并显式省略。
    support_entry = next(
        entry for entry in pack["evidence"] if entry["item_id"] == str(support)
    )
    assert len(support_entry["quote"]) == 241
    assert support_entry["quote"].endswith("…")
    # 没有栏目、没有立场、没有反方之外的东西都要如实说。
    assert "选题未关联栏目" in pack["coverage"]["gaps"]
    assert "没有已确认的立场可参考" in pack["coverage"]["gaps"]

    refs = await topic_knowledge_service.list_topics_for_item(
        session, workspace_id=UUID(workspace_id), item_id=support
    )
    assert len(refs) == 1
    assert refs[0].topic_id == topic_id


async def test_human_state_writes_events_once(
    session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    topic_id = await _seed_topic(session, workspace_id)
    item_id = await _seed_item(session, workspace_id)
    await topic_knowledge_service.link(
        session,
        workspace_id=UUID(workspace_id),
        topic_id=topic_id,
        payload=TopicKnowledgeCreate(item_id=item_id),
        created_by=uuid4(),
    )

    confirmed = await topic_knowledge_service.set_state(
        session,
        workspace_id=UUID(workspace_id),
        topic_id=topic_id,
        item_id=item_id,
        payload=TopicKnowledgeUpdate(state="CONFIRMED"),
        user_id=uuid4(),
    )
    assert confirmed.state == "CONFIRMED"
    assert await _event_count(session, workspace_id, item_id) == 1

    # 重复确认不是第二次接受：状态没变，事件不写。
    await topic_knowledge_service.set_state(
        session,
        workspace_id=UUID(workspace_id),
        topic_id=topic_id,
        item_id=item_id,
        payload=TopicKnowledgeUpdate(state="CONFIRMED"),
        user_id=uuid4(),
    )
    assert await _event_count(session, workspace_id, item_id) == 1

    await topic_knowledge_service.set_state(
        session,
        workspace_id=UUID(workspace_id),
        topic_id=topic_id,
        item_id=item_id,
        payload=TopicKnowledgeUpdate(state="REJECTED"),
        user_id=uuid4(),
    )
    assert await _event_count(session, workspace_id, item_id) == 2

    # 被否掉的关系不再进证据包。
    pack = await topic_knowledge_service.context_pack(
        session,
        workspace_id=UUID(workspace_id),
        user_id=uuid4(),
        topic_id=topic_id,
    )
    assert pack["evidence"] == []
    assert pack["coverage"]["rejected"] == 1


async def test_context_tool_trims_to_budget_and_admits_it(
    session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    topic_id = await _seed_topic(session, workspace_id)
    run_id = await _seed_run(session, workspace_id)
    for index in range(10):
        item_id = await _seed_item(
            session,
            workspace_id,
            body=f"第 {index} 条素材。" * 80,
            quote=f"第 {index} 条素材的原文。" * 40,
            source_grade="PRIMARY",
        )
        await topic_knowledge_service.link(
            session,
            workspace_id=UUID(workspace_id),
            topic_id=topic_id,
            payload=TopicKnowledgeCreate(item_id=item_id),
            created_by=uuid4(),
        )
    await session.commit()

    async with privileged_worker_session() as tool_session:
        ctx = AgentToolContext(
            session=tool_session,
            workspace_id=UUID(workspace_id),
            user_id=uuid4(),
            run_id=run_id,
        )
        result = await execute_tool(
            ctx, "topic.context", {"topic_id": str(topic_id), "budget_tokens": 200}
        )

    assert result.ok
    assert result.truncated is True
    assert result.data["truncated"] is True
    assert len(result.data["evidence"]) < 10
    assert result.data["coverage"]["evidence_total"] == 10
    assert result.coverage == "partial"
    assert any("预算裁剪" in gap for gap in result.gaps)


async def test_knowledge_link_tool_writes_pending(
    session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    topic_id = await _seed_topic(session, workspace_id)
    item_id = await _seed_item(session, workspace_id)
    run_id = await _seed_run(session, workspace_id)

    async with privileged_worker_session() as tool_session:
        ctx = AgentToolContext(
            session=tool_session,
            workspace_id=UUID(workspace_id),
            user_id=uuid4(),
            run_id=run_id,
        )
        result = await execute_tool(
            ctx,
            "knowledge.link",
            {
                "topic_id": str(topic_id),
                "item_id": str(item_id),
                "relation": "CONTRASTS",
                "weight": 0.8,
                "note": "反方证据",
            },
        )

    assert result.ok
    assert result.data["state"] == "PENDING"
    assert result.data["relation"] == "CONTRASTS"


async def test_api_confirms_rejects_and_reverse_looks_up(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    topic_id = await _seed_topic(session, workspace_id)
    item_id = await _seed_item(session, workspace_id)

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/topics/{topic_id}/knowledge",
        json={"item_id": str(item_id), "relation": "SUPPORTS", "weight": 0.9},
    )
    assert created.status_code == 201, created.text
    assert created.json()["state"] == "CONFIRMED"

    listed = await client.get(
        f"{API}/workspaces/{workspace_id}/topics/{topic_id}/knowledge"
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["item_id"] == str(item_id)

    rejected = await client.patch(
        f"{API}/workspaces/{workspace_id}/topics/{topic_id}/knowledge/{item_id}",
        json={"relation": "SUPPORTS", "state": "REJECTED", "note": "不相关"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["state"] == "REJECTED"

    refs = await client.get(
        f"{API}/workspaces/{workspace_id}/knowledge/items/{item_id}/topics"
    )
    assert refs.status_code == 200, refs.text
    assert refs.json()[0]["topic_id"] == str(topic_id)
    assert refs.json()[0]["state"] == "REJECTED"

    # 人建关系记一次 ACCEPTED，否掉记一次 REJECTED。
    assert await _event_count(session, workspace_id, item_id) == 2


async def test_cannot_link_an_item_from_another_workspace(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    other = await client.post(f"{API}/workspaces", json={"name": f"other-{uuid4()}"})
    assert other.status_code == 201, other.text
    other_id = other.json()["id"]

    topic_id = await _seed_topic(session, workspace_id)
    foreign_item = await _seed_item(session, other_id)

    with pytest.raises(Exception) as exc:
        await topic_knowledge_service.link(
            session,
            workspace_id=UUID(workspace_id),
            topic_id=topic_id,
            payload=TopicKnowledgeCreate(item_id=foreign_item),
            created_by=uuid4(),
        )
    assert "没有这条知识" in str(exc.value)

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": other_id})
    await admin.dispose()

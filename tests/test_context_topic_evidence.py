"""上下文证据段：装谁的证据。

这组用例守的是一条**语义**不变量，不是数值：

    成稿时喂给模型的证据，必须就是深入阶段为这道选题采到的那批。

改造前它不是这样：``_evidence_section`` 按 ``discovered_at`` 取最近 8 条外部
事件，与正在写哪个选题无关。于是「选题深入」和「成稿」用的是两批材料，而两边
都不报错 —— 用户看到的是「我深入时找到的那篇报告，正文里根本没出现」。

所以这里不测检索、不测预算，只测**归属**与**去重**：

- 本选题的关系行进证据段，与它无关的更新事件不进（哪怕更新鲜）；
- 反方证据权重再低也不被挤掉，且自带标签；
- 已经作为编号证据进过 prompt 的事件，不再以背景身份出现第二遍；
- 一条关系都没有时退回通用背景（旧行为），而不是证据段空着。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.context import builder
from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.models.event import ExternalEvent, SourceType
from xing.models.topic import Topic, TopicEvent

API = "/api/v1"


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"ev-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _event(
    session,
    workspace_id: UUID,
    *,
    title: str,
    summary: str,
    discovered_at: datetime,
    url: str | None = None,
    source_type: str = SourceType.NEWS,
) -> ExternalEvent:
    row = ExternalEvent(
        workspace_id=workspace_id,
        source_type=source_type,
        external_id=f"{title}-{uuid4()}",
        title=title,
        summary=summary,
        url=url,
        discovered_at=discovered_at,
    )
    session.add(row)
    return row


async def _seed(workspace_id: UUID) -> dict[str, UUID]:
    """两条关系 + 一条无关的新事件。

    无关事件刻意给**最新**的 ``discovered_at``：改造前它会排第一，改造后它
    必须完全不出现 —— 否则「按时间取最近」的老逻辑就又漏回来了。
    """
    now = datetime.now(UTC)
    async with privileged_worker_session() as session:
        topic = Topic(workspace_id=workspace_id, title="AI 降低创作门槛")
        other = Topic(workspace_id=workspace_id, title="另一个选题")
        session.add_all([topic, other])
        await session.flush()

        support = await _event(
            session,
            workspace_id,
            title="内容生产成本下降三成",
            summary="某机构测算，生成环节成本下降约三成。",
            discovered_at=now - timedelta(hours=6),
            url="https://example.com/cost",
        )
        contra = await _event(
            session,
            workspace_id,
            title="同质化投诉上升",
            summary="平台侧同质化投诉同比上升。",
            discovered_at=now - timedelta(hours=5),
        )
        unrelated = await _event(
            session,
            workspace_id,
            title="无关的最新热点",
            summary="这条与任何选题都没有关系。",
            discovered_at=now,
        )
        await session.flush()

        session.add_all(
            [
                TopicEvent(topic_id=topic.id, event_id=support.id, role="SUPPORTING", weight=1.0),
                # 反方权重刻意压到 0.1：按 weight 一把排，它会掉到后面去。
                TopicEvent(topic_id=topic.id, event_id=contra.id, role="CONTRADICTING", weight=0.1),
            ]
        )
        await session.commit()
        ids = {
            "topic": topic.id,
            "other": other.id,
            "support": support.id,
            "contra": contra.id,
            "unrelated": unrelated.id,
        }
    return ids


async def _build(workspace_id: UUID, **kwargs):
    async with privileged_worker_session() as session:
        return await builder.build(session, workspace_id=workspace_id, **kwargs)


async def test_evidence_comes_from_the_topic_not_the_latest_events(workspace) -> None:
    ids = await _seed(UUID(workspace["id"]))

    context = await _build(UUID(workspace["id"]), topic_id=ids["topic"])

    titles = [line.title for line in context.evidence]
    assert "内容生产成本下降三成" in titles
    assert "同质化投诉上升" in titles
    # 更新鲜、但与本选题毫无关系的事件不能进证据段。
    assert "无关的最新热点" not in titles


async def test_contradicting_evidence_survives_a_low_weight(workspace) -> None:
    ids = await _seed(UUID(workspace["id"]))

    context = await _build(UUID(workspace["id"]), topic_id=ids["topic"])

    by_title = {line.title: line for line in context.evidence}
    contra = by_title["同质化投诉上升"]
    assert contra.role == "CONTRADICTING"
    # 标签要在文本里，不能只在数据里：模型读到的是 ``text``。
    assert "反方" in contra.text
    # 主证据之后、支撑证据之前 —— 不挤掉主证据，也不被低权重排到最后。
    roles = [line.role for line in context.evidence]
    assert roles.index("CONTRADICTING") < roles.index("SUPPORTING")


async def test_cited_events_do_not_repeat_as_background(workspace) -> None:
    ids = await _seed(UUID(workspace["id"]))

    context = await _build(
        UUID(workspace["id"]),
        topic_id=ids["topic"],
        exclude_event_ids=[ids["support"]],
    )

    titles = [line.title for line in context.evidence]
    assert "内容生产成本下降三成" not in titles
    assert "同质化投诉上升" in titles


async def test_topic_without_relations_falls_back_to_recent_events(workspace) -> None:
    ids = await _seed(UUID(workspace["id"]))

    context = await _build(UUID(workspace["id"]), topic_id=ids["other"])

    # 一道没有任何关系的选题：退回「按时间取最近」，而不是让证据段空着。
    titles = [line.title for line in context.evidence]
    assert "无关的最新热点" in titles


async def test_without_topic_the_old_path_is_unchanged(workspace) -> None:
    await _seed(UUID(workspace["id"]))

    context = await _build(UUID(workspace["id"]))

    titles = [line.title for line in context.evidence]
    assert "无关的最新热点" in titles
    # 旧路径不按选题过滤，也不带关系语义。
    assert all(line.role is None for line in context.evidence)
    assert all(line.event_id is None for line in context.evidence)


async def test_self_asset_events_are_not_evidence(workspace) -> None:
    """自有资产引文不是外部事实 —— 两条路径都必须排除它。"""
    now = datetime.now(UTC)
    workspace_id = UUID(workspace["id"])
    async with privileged_worker_session() as session:
        topic = Topic(workspace_id=workspace_id, title="自有引文")
        session.add(topic)
        await session.flush()
        asset_event = await _event(
            session,
            workspace_id,
            title="我自己去年写过的一句",
            summary="这句是我写的，不该被当成外部证据。",
            discovered_at=now,
            source_type=SourceType.ASSET,
        )
        await session.flush()
        session.add(
            TopicEvent(topic_id=topic.id, event_id=asset_event.id, role="SUPPORTING", weight=1.0)
        )
        await session.commit()
        topic_id = topic.id

    context = await _build(workspace_id, topic_id=topic_id)

    assert "我自己去年写过的一句" not in [line.title for line in context.evidence]


async def test_the_prompt_actually_carries_the_contradiction(workspace) -> None:
    """从库到 prompt 的最后一公里。

    前面几条断言的是 ``build()`` 的返回值。但值对了、没进 prompt，用户看到的
    还是一面临证 —— 而这一步（``_build_prompt``）恰好是纯函数，可以直接验。
    """
    from xing.worker.graph_writer_support import _build_prompt

    ids = await _seed(UUID(workspace["id"]))
    context = await _build(UUID(workspace["id"]), topic_id=ids["topic"])

    prompt = _build_prompt(
        title="AI 降低创作门槛",
        content_type="GENERAL",
        brief="写一篇关于创作门槛的观察。",
        research=None,
        evidence=[],
        context=context,
    )

    assert "同质化投诉上升" in prompt
    assert "反方" in prompt
    # 背景段必须明说不许编号 —— 这条约束在 ``render.background`` 里，
    # 换成选题证据后依然要给。
    assert "不要在正文里标注编号" in prompt

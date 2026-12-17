"""热榜热搜进入发现线索候选池：读取、去重、判定落库与调研解析。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.agents import runtime as agent_runtime
from xing.agents.model_resolver import ResolvedChat
from xing.agents.pricing import price_of
from xing.agents.provider import LlmResponse
from xing.core.config import settings
from xing.db.worker import WorkerSession
from xing.models.event import ExternalEvent
from xing.models.hotlist import HotlistItem, HotlistSource
from xing.models.lead import LeadVerdict
from xing.models.task import Task
from xing.services import brief_service, lead_service
from xing.services.hotlist_candidates import HotlistCandidateEvent

API = "/api/v1"


@pytest.fixture
async def cleanup():
    state: dict[str, list[str]] = {"workspaces": [], "platforms": []}
    yield state
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.begin() as conn:
            if state["platforms"]:
                await conn.execute(
                    text("delete from hotlist_sources where platform = any(:platforms)"),
                    {"platforms": state["platforms"]},
                )
            if state["workspaces"]:
                await conn.execute(
                    text("delete from workspaces where id = any(:ids)"),
                    {"ids": [UUID(ws) for ws in state["workspaces"]]},
                )
    finally:
        await admin.dispose()


async def _workspace(client: AsyncClient, cleanup: dict[str, list[str]]) -> str:
    response = await client.post(f"{API}/workspaces", json={"name": f"hot-lead-{uuid4().hex[:8]}"})
    assert response.status_code == 201, response.text
    workspace_id = response.json()["id"]
    cleanup["workspaces"].append(workspace_id)
    return workspace_id


async def _seed_hotlist(
    cleanup: dict[str, list[str]],
    *,
    title: str,
    rank: int = 1,
    source_type: str = "SOCIAL",
    source_kind: str = "UGC",
) -> tuple[str, HotlistItem]:
    platform = f"testhot{uuid4().hex[:8]}"
    cleanup["platforms"].append(platform)
    now = datetime.now(UTC)
    async with WorkerSession() as session:
        source = HotlistSource(
            platform=platform,
            name="测试热搜",
            category="综合",
            source_type=source_type,
            source_kind=source_kind,
            enabled=True,
            sort_order=0,
        )
        item = HotlistItem(
            platform=platform,
            item_key=f"key-{uuid4().hex[:10]}",
            rank=rank,
            title=title,
            url=f"https://example.com/hotlist/{uuid4().hex}",
            heat=1_000_000,
            heat_text="100万",
            is_new=True,
            published_at=now,
            first_seen_at=now,
            last_seen_at=now,
        )
        session.add(source)
        await session.flush()
        session.add(item)
        await session.commit()
        await session.refresh(item)
        return platform, item


async def test_load_candidates_includes_hotlist_and_dedupes_existing_event(client, cleanup):
    workspace_id = await _workspace(client, cleanup)
    platform, item = await _seed_hotlist(cleanup, title="地铁新规今天开始实施")

    async with WorkerSession() as session:
        rows = await lead_service.load_candidates(session, UUID(workspace_id), hours=48)
        hot = [
            event
            for event, _source in rows
            if isinstance(event, HotlistCandidateEvent) and event.id == item.id
        ]
        assert len(hot) == 1
        assert hot[0].feed_kind == "HOT_LIST"
        assert hot[0].heat_rank == item.rank
        assert hot[0].external_id == f"newsnow:{platform}:{item.item_key}"

        # 如果该热榜已调研并写入 external_events，候选池不能再把它算两次。
        session.add(
            ExternalEvent(
                workspace_id=UUID(workspace_id),
                source_type="SOCIAL",
                source_kind="UGC",
                external_id=f"newsnow:{platform}:{item.item_key}",
                title=item.title,
                url=item.url,
                source_platform=f"newsnow:{platform}",
                feed_kind="HOT_LIST",
                heat_rank=item.rank,
                heat_value=float(item.heat or 0),
            )
        )
        await session.commit()

        rows_after = await lead_service.load_candidates(session, UUID(workspace_id), hours=48)
        matching = [
            event
            for event, _source in rows_after
            if getattr(event, "external_id", None) == f"newsnow:{platform}:{item.item_key}"
        ]
        assert len(matching) == 1
        assert isinstance(matching[0], ExternalEvent)


async def test_hotlist_can_appear_in_hot_leads_without_tenant_event_side_effect(
    client, cleanup
):
    workspace_id = await _workspace(client, cleanup)
    _, item = await _seed_hotlist(cleanup, title="城市地铁新规引发热议")

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/leads",
        params={"kind": "hot", "limit": 20, "hours": 48},
    )
    assert response.status_code == 200, response.text
    leads = response.json()
    matched = next((lead for lead in leads if lead["title"] == item.title), None)
    assert matched is not None
    assert matched["event_id"] == str(item.id)
    assert any("测试热搜" in name for name in matched["source_names"])

    async with WorkerSession() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(ExternalEvent)
            .where(ExternalEvent.workspace_id == UUID(workspace_id))
        )
    assert int(count or 0) == 0


async def _activate_matching_strategy(client: AsyncClient, workspace_id: str) -> None:
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/strategies",
        json={
            "name": "通勤战略",
            "strategy_config": {
                "positioning": "写城市通勤现场",
                "content_directions": ["地铁", "通勤"],
                "pillars": [
                    {
                        "name": "日常现场",
                        "share": 0.4,
                        "rule": "写地铁通勤场景",
                    }
                ],
            },
        },
    )
    assert created.status_code == 201, created.text
    activated = await client.post(
        f"{API}/workspaces/{workspace_id}/strategies/{created.json()['id']}/activate"
    )
    assert activated.status_code == 200, activated.text


class _FakeProvider:
    name = "fake"
    calls = 0

    async def complete(self, **kwargs: Any) -> LlmResponse:
        self.calls += 1
        system = str(kwargs.get("system") or "")
        if "责任编辑" in system:
            payload = (
                '{"clues":[{"tier":"topic","kind":"scene","pillar_id":"p1",'
                '"headline":"地铁里的新规矩","angle":"写通勤现场",'
                '"evidence":"地铁新规今天开始实施","evidence_field":"title","confidence":0.86}]}'
            )
        else:
            payload = (
                '{"identity":"写城市通勤现场","pillars":[{"id":"p1","name":"日常现场",'
                '"share":0.4,"must_have":["地铁通勤场景"],"must_not":[],'
                '"example_angles":["地铁里的新规矩"],"content_terms":["地铁","通勤"]}],'
                '"guards":[]}'
            )
        return LlmResponse(text=payload, input_tokens=1, output_tokens=1, model="fake")


async def test_match_materializes_and_judges_hotlist_candidate(client, cleanup, monkeypatch):
    workspace_id = await _workspace(client, cleanup)
    platform, item = await _seed_hotlist(cleanup, title="地铁新规今天开始实施")
    await _activate_matching_strategy(client, workspace_id)

    fake = _FakeProvider()
    monkeypatch.setattr(brief_service, "get_provider", lambda: fake)

    async def fake_resolve_chat(_session: Any, _run: Any) -> ResolvedChat:
        return ResolvedChat(
            provider=fake,
            model="stub-1",
            fast_model="stub-1",
            smart_model="stub-1",
            price=price_of("stub-1"),
            billing_mode="PLATFORM",
            connection_id=None,
            provider_ref="fake:test",
        )

    monkeypatch.setattr(agent_runtime, "resolve_chat", fake_resolve_chat)

    # GET 必须只读：不能因为刷新页面就调模型或写 verdict。
    response = await client.get(
        f"{API}/workspaces/{workspace_id}/leads",
        params={"kind": "match", "limit": 12, "hours": 48},
    )
    assert response.status_code == 200, response.text
    assert fake.calls == 0
    assert all(lead["title"] != item.title for lead in response.json())

    # 判定是显式 POST，走 Agent Runtime 账本。
    judged = await client.post(
        f"{API}/workspaces/{workspace_id}/leads/judge",
        params={"kind": "match", "limit": 12, "hours": 48},
    )
    assert judged.status_code == 200, judged.text
    assert fake.calls > 0

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/leads",
        params={"kind": "match", "limit": 12, "hours": 48},
    )
    assert response.status_code == 200, response.text
    leads = response.json()
    matched = next((lead for lead in leads if lead["title"] == item.title), None)
    assert matched is not None
    assert matched["verdict"]["tier"] == "topic"
    assert matched["event_id"] != str(item.id)

    async with WorkerSession() as session:
        event = await session.get(ExternalEvent, UUID(matched["event_id"]))
        assert event is not None
        assert event.external_id == f"newsnow:{platform}:{item.item_key}"
        verdicts = (
            await session.execute(
                select(LeadVerdict).where(
                    LeadVerdict.workspace_id == UUID(workspace_id),
                    LeadVerdict.event_id == event.id,
                )
            )
        ).scalars().all()
        assert len(verdicts) == 1
        assert verdicts[0].tier == "topic"

    # 第二次读取应复用缓存，不再额外调用判决模型。
    calls_before = fake.calls
    again = await client.get(
        f"{API}/workspaces/{workspace_id}/leads",
        params={"kind": "match", "limit": 12, "hours": 48},
    )
    assert again.status_code == 200, again.text
    assert any(lead["title"] == item.title for lead in again.json())
    assert fake.calls == calls_before

    # 主动“再判一批”也必须走相关性预筛，不能退回旧的按热度补齐 match_pool。
    def _legacy_should_not_run(*_args: Any, **_kwargs: Any):
        raise AssertionError("judge endpoint must use match_pool_by_relevance")

    monkeypatch.setattr(lead_service, "match_pool", _legacy_should_not_run)
    judged = await client.post(
        f"{API}/workspaces/{workspace_id}/leads/judge",
        params={"kind": "match", "limit": 10, "hours": 48},
    )
    assert judged.status_code == 200, judged.text


async def test_workflow_resolves_virtual_hotlist_event_id(client, cleanup):
    workspace_id = await _workspace(client, cleanup)
    platform, item = await _seed_hotlist(cleanup, title="地铁新规今天开始实施")

    response = await client.post(
        f"{API}/workspaces/{workspace_id}/workflows",
        json={"seed_type": "event", "event_id": str(item.id)},
    )
    assert response.status_code == 201, response.text
    workflow_id = response.json()["workflow_id"]
    raw_task_id = workflow_id.removeprefix("seed_")

    async with WorkerSession() as session:
        task = await session.get(Task, UUID(raw_task_id))
        assert task is not None
        materialized_id = UUID(str(task.input["event_id"]))
        assert materialized_id != item.id
        event = await session.get(ExternalEvent, materialized_id)
        assert event is not None
        assert event.external_id == f"newsnow:{platform}:{item.item_key}"
        assert event.workspace_id == UUID(workspace_id)


async def test_match_default_window_includes_events_older_than_48_hours(
    client, cleanup, monkeypatch
):
    workspace_id = await _workspace(client, cleanup)
    await _activate_matching_strategy(client, workspace_id)

    old_moment = datetime.now(UTC) - timedelta(hours=120)
    async with WorkerSession() as session:
        old_event = ExternalEvent(
            workspace_id=UUID(workspace_id),
            source_type="RSS",
            source_kind="MEDIA",
            external_id=f"old-{uuid4().hex}",
            title="地铁新规今天开始实施",
            url=f"https://example.com/{uuid4().hex}",
            discovered_at=old_moment,
            source_published_at=old_moment,
        )
        session.add(old_event)
        await session.commit()
        await session.refresh(old_event)
        old_event_id = str(old_event.id)

    fake = _FakeProvider()
    monkeypatch.setattr(brief_service, "get_provider", lambda: fake)

    async def fake_resolve_chat(_session: Any, _run: Any) -> ResolvedChat:
        return ResolvedChat(
            provider=fake,
            model="stub-1",
            fast_model="stub-1",
            smart_model="stub-1",
            price=price_of("stub-1"),
            billing_mode="PLATFORM",
            connection_id=None,
            provider_ref="fake:test",
        )

    monkeypatch.setattr(agent_runtime, "resolve_chat", fake_resolve_chat)
    judged = await client.post(
        f"{API}/workspaces/{workspace_id}/leads/judge",
        params={"kind": "match", "limit": 12},
    )
    assert judged.status_code == 200, judged.text

    default = await client.get(
        f"{API}/workspaces/{workspace_id}/leads",
        params={"kind": "match", "limit": 12},
    )
    assert default.status_code == 200, default.text
    assert any(lead["event_id"] == old_event_id for lead in default.json())

    short = await client.get(
        f"{API}/workspaces/{workspace_id}/leads",
        params={"kind": "match", "limit": 12, "hours": 48},
    )
    assert short.status_code == 200, short.text
    assert all(lead["event_id"] != old_event_id for lead in short.json())

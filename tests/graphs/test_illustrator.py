"""illustrator 槽位图（D4）：四种去向的显式路由 + 整条槽位流程。

service 用假的（不碰素材库/网络/生图），只验「图有没有按该走的顺序走」：
库路径 / 生成路径 / 跳过路径各一条 + 路由函数本身。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.graphs import illustrator as ill_graph
from xing.graphs.runtime import invoke_graph
from xing.models.runtime import AgentRun


@pytest.fixture
async def tenant():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'ill-graph-test') returning id"
                ),
                {"email": f"ill-graph-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('ill-graph-test', :uid) returning id"
                ),
                {"uid": user_id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into workspace_members (workspace_id, user_id, role) "
                "values (:ws, :uid, 'OWNER')"
            ),
            {"ws": ws_id, "uid": user_id},
        )
    yield ws_id, user_id
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": ws_id})
        await conn.execute(text("delete from users where id = :id"), {"id": user_id})
    await admin.dispose()
    await dispose_worker()


class _FakeService:
    def __init__(self, *, action: str, has_asset: bool = True) -> None:
        self.calls: list[str] = []
        self._action = action
        self._has_asset = has_asset

    async def open(self, payload: Any) -> dict[str, Any]:
        self.calls.append("open")
        return {"slot_id": str((payload or {}).get("slot_id") or "s1"), "auto_attach": True}

    async def search(self) -> dict[str, Any]:
        self.calls.append("search")
        return {"library_count": 2, "web_count": 1}

    async def inspect(self) -> dict[str, Any]:
        self.calls.append("inspect")
        return {"library": 1, "web": 1}

    async def decide(self) -> dict[str, Any]:
        self.calls.append("decide")
        return {
            "action": self._action,
            "score": 0.9,
            "reason": "ok",
            "asset_id": None,
            "web_index": None,
        }

    async def materialize(self, decision: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(f"materialize:{decision.get('action')}")
        return {
            "asset_id": "asset-1" if self._has_asset else None,
            "action": decision.get("action"),
            "source_type": "LIBRARY",
            "score": 0.9,
        }

    async def attach(self, state: dict[str, Any]) -> dict[str, Any]:
        self.calls.append("attach")
        return {
            "slot_id": state.get("slot_id"),
            "action": self._action,
            "media_asset_id": "asset-1" if self._has_asset else None,
            "score": 0.9,
        }

    async def finish(self, state: dict[str, Any]) -> dict[str, Any]:
        self.calls.append("finish")
        return dict(
            state.get("result") or {"slot_id": state.get("slot_id"), "action": self._action}
        )


def test_route_after_decide_is_explicit_and_safe() -> None:
    assert ill_graph.route_after_decide({"decision": {"action": "USE_LIBRARY"}}) == "use_library"
    assert ill_graph.route_after_decide({"decision": {"action": "USE_WEB"}}) == "use_web"
    assert ill_graph.route_after_decide({"decision": {"action": "GENERATE"}}) == "generate"
    assert ill_graph.route_after_decide({"decision": {"action": "SKIP"}}) == "skip"
    # 不认识的 action 一律跳过：绝不能因为拼写错误就跑去生图（那要花钱）
    assert ill_graph.route_after_decide({"decision": {"action": "GENERAT"}}) == "skip"
    assert ill_graph.route_after_decide({}) == "skip"


async def _run(ws: UUID, user: UUID, service: _FakeService) -> dict[str, Any]:
    return await invoke_graph(
        ill_graph.ILLUSTRATOR_GRAPH,
        agent_name=ill_graph.AGENT_NAME,
        workspace_id=ws,
        user_id=user,
        input={"input": {"slot_id": "s1"}},
        goal="槽位选图",
        max_steps=3,
        max_cost=Decimal("0.2"),
        service=service,
    )


async def _last_run(ws: UUID) -> AgentRun:
    async with privileged_worker_session() as session:
        rows = list(
            (
                await session.execute(
                    select(AgentRun)
                    .where(AgentRun.workspace_id == ws)
                    .order_by(AgentRun.started_at)
                )
            ).scalars()
        )
    return rows[-1]


async def test_library_path_goes_search_inspect_decide_attach_finish(tenant) -> None:
    ws, user = tenant
    service = _FakeService(action="USE_LIBRARY")
    out = await _run(ws, user, service)
    assert service.calls == [
        "open",
        "search",
        "inspect",
        "decide",
        "materialize:USE_LIBRARY",
        "attach",
        "finish",
    ]
    assert out["result"]["media_asset_id"] == "asset-1"
    run = await _last_run(ws)
    assert run.status == "SUCCEEDED"
    assert run.agent_name == "illustrator"


async def test_generate_path_materializes_with_generate(tenant) -> None:
    ws, user = tenant
    service = _FakeService(action="GENERATE")
    await _run(ws, user, service)
    assert "materialize:GENERATE" in service.calls
    assert "attach" in service.calls


async def test_skip_path_never_touches_materialize_or_attach(tenant) -> None:
    ws, user = tenant
    service = _FakeService(action="SKIP", has_asset=False)
    out = await _run(ws, user, service)
    assert service.calls == ["open", "search", "inspect", "decide", "finish"]
    assert out["result"]["action"] == "SKIP"
    assert out["result"].get("media_asset_id") is None


async def test_generate_without_asset_still_finishes(tenant) -> None:
    ws, user = tenant
    service = _FakeService(action="GENERATE", has_asset=False)
    out = await _run(ws, user, service)
    assert out["result"]["media_asset_id"] is None
    assert service.calls[-2:] == ["attach", "finish"]


class _FakeContentService:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def load(self, payload: Any) -> dict[str, Any]:
        self.calls.append("load")
        assert (payload or {}).get("content_id") == "c1"
        return {
            "content_id": "c1",
            "version_number": 1,
            "max_inline": 3,
            "style_key": "editorial_film",
        }

    async def plan(self) -> dict[str, Any]:
        self.calls.append("plan")
        return {"used_fallback": True, "slot_count": 3}

    async def persist(self) -> dict[str, Any]:
        self.calls.append("persist")
        return {
            "content_id": "c1",
            "version_number": 1,
            "plan_id": "p1",
            "slot_ids": ["s1", "s2", "s3"],
            "slot_task_ids": ["t1", "t2", "t3"],
        }


async def test_illustrate_content_graph_runs_load_plan_persist(tenant) -> None:
    """content 级（D4 的另一半）：正文 → 配图计划 → 槽位 → 排 illustrate_slot 任务。"""
    ws, user = tenant
    service = _FakeContentService()
    out = await invoke_graph(
        ill_graph.ILLUSTRATOR_PLAN_GRAPH,
        agent_name=ill_graph.AGENT_NAME,
        workspace_id=ws,
        user_id=user,
        input={"input": {"content_id": "c1"}},
        goal="拆配图槽位",
        max_steps=3,
        service=service,
    )
    assert service.calls == ["load", "plan", "persist"]
    assert out["used_fallback"] is True
    assert out["slot_count"] == 3
    result = out["result"]
    assert result["plan_id"] == "p1"
    assert result["slot_ids"] == ["s1", "s2", "s3"]
    assert result["slot_task_ids"] == ["t1", "t2", "t3"]
    run = await _last_run(ws)
    assert run.status == "SUCCEEDED"
    assert run.agent_name == "illustrator"

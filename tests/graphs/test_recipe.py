"""recipe 通用图模板（C3）：一条定义驱动的 loop，15 个 recipe key 共用。

service 用假的：验「tool 步 → model 步 → validate」的路径、schema 动态建模、
循环边界，以及模型调用记了账（output_mode=json_schema）。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.graphs import recipe as recipe_graph
from xing.graphs.runtime import invoke_graph
from xing.models.runtime import AgentRun, LlmCall


@pytest.fixture
async def tenant():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'recipe-graph-test') returning id"
                ),
                {"email": f"recipe-graph-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('recipe-graph-test', :uid) returning id"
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


OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["title", "body", "facts_used"],
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": 120},
        "body": {"type": "string", "minLength": 1, "maxLength": 320},
        "facts_used": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["claim", "quote"],
                "properties": {"claim": {"type": "string"}, "quote": {"type": "string"}},
            },
        },
        "self_check": {"type": "object"},
    },
    "additionalProperties": False,
}


def test_model_from_schema_builds_nested_contract() -> None:
    model = recipe_graph.model_from_schema("RecipeOutput", OUTPUT_SCHEMA)
    instance = model.model_validate(
        {"title": "t", "body": "b", "facts_used": [{"claim": "c", "quote": "q"}]}
    )
    assert instance.title == "t"
    with pytest.raises(ValidationError):
        model.model_validate({"title": "t"})  # 缺 required
    with pytest.raises(ValidationError):
        model.model_validate({"title": "t", "body": "b", "facts_used": [], "extra": 1})  # forbid


def test_model_from_schema_keeps_nullable_union_types() -> None:
    schema = {
        "type": "object",
        "required": ["bio"],
        "properties": {
            "bio": {"type": ["string", "null"], "maxLength": 20},
            "evidence": {
                "type": "object",
                "properties": {
                    "bio": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["note"],
                            "properties": {"note": {"type": ["string", "null"]}},
                        },
                    }
                },
            },
        },
        "additionalProperties": False,
    }
    model = recipe_graph.model_from_schema("NullableOutput", schema)
    assert model.model_validate({"bio": "x"}).bio == "x"
    assert model.model_validate({"bio": None}).bio is None
    assert (
        model.model_validate({"bio": "x", "evidence": {"bio": [{"note": None}]}}).evidence
        is not None
    )
    with pytest.raises(ValidationError):
        model.model_validate({"bio": {"value": "x"}})  # 可空联合类型不能退化成 Any
    with pytest.raises(ValidationError):
        model.model_validate({"bio": "x" * 21})


def test_route_after_step_stops_when_cursor_reaches_end() -> None:
    steps = [{"type": "tool"}, {"type": "model"}]
    assert recipe_graph.route_after_step({"steps": steps, "cursor": 0}) == "step"
    assert recipe_graph.route_after_step({"steps": steps, "cursor": 1}) == "step"
    assert recipe_graph.route_after_step({"steps": steps, "cursor": 2}) == "validate"


class _FakeRecipe:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.prompt_previous: list[dict[str, Any] | None] = []
        self.steps = 0

    async def resolve(self, payload: Any) -> dict[str, Any]:
        self.calls.append("resolve")
        assert payload.get("recipe_key") == "variant.post"
        return {
            "recipe_key": "variant.post",
            "version": 4,
            "output_schema": OUTPUT_SCHEMA,
            "steps": [{"type": "tool", "tool": "content.evidence"}, {"type": "model"}],
        }

    async def build_prompt(self, step: Any, previous: Any) -> dict[str, Any]:
        self.calls.append("build_prompt")
        self.prompt_previous.append(dict(previous) if previous else None)
        return {
            "system": "你是 XING 的配方执行器。",
            "prompt": "RECIPE: variant.post\n请输出 JSON。",
            "purpose": "generate",
            "temperature": None,
            "max_output_tokens": 800,
        }

    async def run_tool(self, step: Any, previous: Any) -> dict[str, Any]:
        self.calls.append("run_tool")
        assert (step or {}).get("tool") == "content.evidence"
        return {"evidence": [{"quote": "原文引语"}]}

    async def note_step(self) -> None:
        self.steps += 1

    async def validate_and_finish(self, output: Any) -> dict[str, Any]:
        self.calls.append("validate_and_finish")
        assert output.get("title") and output.get("body"), "最终输出要过 schema"
        return {
            "recipe_run_id": str(uuid4()),
            "agent_run_id": str(uuid4()),
            "output": dict(output),
            "cost": "0.0001",
        }


async def test_recipe_graph_runs_tool_then_model_then_validate(tenant) -> None:
    ws, user = tenant
    service = _FakeRecipe()
    out = await invoke_graph(
        recipe_graph.RECIPE_GRAPH,
        agent_name=recipe_graph.AGENT_NAME,
        workspace_id=ws,
        user_id=user,
        input={"recipe_key": "variant.post", "input": {"source_asset_id": "a1"}},
        goal="跑一个配方",
        max_steps=6,
        max_cost=Decimal("0.5"),
        service=service,
    )
    assert service.calls == ["resolve", "run_tool", "build_prompt", "validate_and_finish"]
    assert service.prompt_previous[0] == {"evidence": [{"quote": "原文引语"}]}, (
        "model 步要看到上一步（tool）的输出"
    )
    result = out["result"]
    assert result["output"]["title"]
    assert result["recipe_run_id"]

    async with privileged_worker_session() as session:
        runs = list(
            (await session.execute(select(AgentRun).where(AgentRun.workspace_id == ws))).scalars()
        )
        run = runs[0]
        calls = list(
            (await session.execute(select(LlmCall).where(LlmCall.run_id == run.id))).scalars()
        )
    assert run.status == "SUCCEEDED"
    assert run.step_count == 1, "图里只有 model 步是一次模型调用（= 一个决策步）"
    assert len(calls) == 1
    assert calls[0].purpose == "generate"
    assert calls[0].output_mode == "json_schema"
    assert calls[0].schema_id == "RecipeOutput"


def test_run_recipe_routes_to_graph_handler() -> None:
    """图收口后 ``run_recipe`` 默认走图，不再回落旧 runtime。"""
    from xing.worker.handlers import get_graph_handler, get_handler

    graph = get_graph_handler("run_recipe")
    assert graph is not None
    assert get_handler("run_recipe") is graph

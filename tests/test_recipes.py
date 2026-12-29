"""S3.0 capability registry and Recipe runtime contracts."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy import select

from tests._chat_stub import RespondingChatModel, patch_legacy_recipe_model
from xing.core.dev_identity import ensure_dev_identity
from xing.core.errors import NonRetryableError
from xing.db.worker import privileged_worker_session
from xing.graphs.recipe import model_from_schema
from xing.llm.direct import TaskResponse as LlmResponse
from xing.llm.factory import ChatModel
from xing.llm.ledger import InvalidOutput
from xing.llm.structured import structured
from xing.models.capability import ToolCall
from xing.models.task import Task
from xing.recipes.runtime import (
    RecipeInputInvalid,
    ResolvedRecipe,
    run_recipe,
)
from xing.recipes.tool_gateway import ToolDenied, call_tool
from xing.worker.context import TaskContext
from xing.worker.handlers import get_handler


async def test_registry_lists_echo_and_tools(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    response = await client.get(f"{base}/recipes")
    assert response.status_code == 200, response.text
    recipes = response.json()
    echo = next(item for item in recipes if item["key"] == "recipe.echo")
    assert echo["current_version"] == 1
    assert echo["version"]["output_schema"]["required"] == ["echo", "length"]
    assert echo["version"]["tool_allowlist"] == []

    detail = await client.get(f"{base}/recipes/recipe.echo")
    assert detail.status_code == 200, detail.text
    assert detail.json()["key"] == "recipe.echo"

    tools = await client.get(f"{base}/tools")
    assert tools.status_code == 200, tools.text
    keys = {item["key"] for item in tools.json()}
    assert {"content.read", "format.markdown"} <= keys

async def test_echo_recipe_runs_and_is_auditable(client):
    identity = await ensure_dev_identity()
    assert identity is not None

    result = await run_recipe(
        workspace_id=identity.workspace_id,
        recipe_key="recipe.echo",
        input_data={"text": "你好XING"},
    )

    assert set(result.output) == {"echo", "length"}
    assert isinstance(result.output["length"], int)
    assert result.step_count == 1
    assert result.cost >= 0

    base = f"/api/v1/workspaces/{identity.workspace_id}"
    response = await client.get(f"{base}/recipe-runs/{result.id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recipe_key"] == "recipe.echo"
    assert body["status"] == "SUCCEEDED"
    assert body["output"] == result.output
    assert body["run_id"] == str(result.run_id)

async def test_invalid_recipe_input_is_rejected_before_run():
    identity = await ensure_dev_identity()
    assert identity is not None

    with pytest.raises(RecipeInputInvalid):
        await run_recipe(
            workspace_id=identity.workspace_id,
            recipe_key="recipe.echo",
            input_data={},
        )

async def test_tool_allowlist_is_a_hard_gate():
    with pytest.raises(ToolDenied):
        await call_tool(
            workspace_id=uuid4(),
            run_id=uuid4(),
            recipe_run_id=uuid4(),
            tool_key="format.markdown",
            payload={"text": "hello"},
            allowlist=[],
        )

async def test_format_markdown_records_a_tool_call():
    identity = await ensure_dev_identity()
    assert identity is not None
    result = await run_recipe(
        workspace_id=identity.workspace_id,
        recipe_key="recipe.echo",
        input_data={"text": "tool-call-fixture"},
    )

    output = await call_tool(
        workspace_id=identity.workspace_id,
        run_id=result.run_id,
        recipe_run_id=result.id,
        tool_key="format.markdown",
        payload={"text": "```markdown\n# 标题\n\n正文\n```"},
        allowlist=["format.markdown"],
    )
    assert output == {"markdown": "# 标题\n\n正文"}

    async with privileged_worker_session() as session:
        row = await session.scalar(
            select(ToolCall).where(ToolCall.recipe_run_id == result.id)
        )
    assert row is not None
    assert row.status == "SUCCEEDED"
    assert row.output == {"markdown": "# 标题\n\n正文"}

def test_recipe_errors_are_non_retryable():
    assert issubclass(RecipeInputInvalid, NonRetryableError)

async def test_voice_profile_measures_owned_assets(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    bodies = [
        "我最近反复在想一个问题：为什么很多团队买了工具，写作效率还是没有变化？\n\n"
        "问题不在工具，而在每次都要重新解释上下文。先把资产整理好，再让模型写；"
        "否则它只能写一篇看起来正确、但不像你的文章。",
        "我们做内容时最常见的错误，是把长文直接剪短。标题、开头、证据顺序都没有变，"
        "读者一眼就知道这只是同一篇稿子换了尺寸。\n\n真正要重写的是第一屏和行动。",
    ]
    asset_ids: list[str] = []
    for body in bodies:
        response = await client.post(
            f"{base}/contents",
            json={"title": "风格样本", "body": body},
        )
        assert response.status_code == 201, response.text
        asset_ids.append(response.json()["id"])

    result = await run_recipe(
        workspace_id=identity.workspace_id,
        recipe_key="voice.profile",
        input_data={"asset_ids": asset_ids},
    )
    assert result.output["sample_count"] == 2
    assert result.output["confidence"] == 0.4
    assert result.output["metrics"]["sentence_count"] >= 2
    assert result.output["traits"]

    audit = await client.get(f"{base}/recipe-runs/{result.id}")
    assert audit.status_code == 200, audit.text
    payload = audit.json()
    assert payload["status"] == "SUCCEEDED"
    assert payload["tool_calls"][0]["tool_key"] == "style.measure"

async def test_recipe_run_endpoint_enqueues_worker_task(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    response = await client.post(
        f"{base}/recipes/recipe.echo/runs",
        json={"input": {"text": "queued"}},
    )
    assert response.status_code == 202, response.text
    task_id = response.json()["task_id"]

    task = await client.get(f"{base}/tasks/{task_id}")
    assert task.status_code == 200, task.text
    assert task.json()["task_type"] == "run_recipe"
    assert task.json()["input"]["recipe_key"] == "recipe.echo"
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    unknown = await client.post(
        f"{base}/recipes/not.a.recipe/runs",
        json={"input": {}},
    )
    assert unknown.status_code == 404
def _schema_recipe() -> ResolvedRecipe:
    return ResolvedRecipe(
        id=uuid4(),
        key="test.schema_repair",
        version=1,
        input_schema={},
        output_schema={
            "type": "object",
            "properties": {"body": {"type": "string", "maxLength": 10}},
            "required": ["body"],
            "additionalProperties": False,
        },
        prompt_fragments={"generate": "Return a short body."},
        tool_allowlist=[],
        model_policy={"purpose": "generate", "temperature": 0},
        budget={"max_output_tokens": 100},
        definition={},
    )

def _responding_chat(responder) -> ChatModel:
    return ChatModel(
        llm=RespondingChatModel(responder=responder),
        purpose="generate",
        provider="stub",
        model="stub-1",
        price=None,
        billing_mode="PLATFORM",
    )

async def test_schema_violation_retries_once_with_structured_output():
    calls: list[str] = []

    def responder(_request):
        body = "x" * 20 if not calls else "short"
        calls.append(body)
        return {"body": body}

    model = model_from_schema("RecipeOutput", _schema_recipe().output_schema)
    output = await structured(_responding_chat(responder), model).ainvoke("Return a short body.")
    assert output.body == "short"
    assert len(calls) == 2

async def test_schema_violation_twice_is_terminal():
    calls: list[str] = []

    def responder(_request):
        calls.append("x" * 20)
        return {"body": "x" * 20}

    model = model_from_schema("RecipeOutput", _schema_recipe().output_schema)
    with pytest.raises(InvalidOutput, match="重试"):
        await structured(_responding_chat(responder), model).ainvoke("Return a short body.")
    assert len(calls) == 2
async def test_article_brief_recipe_contract(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    response = await client.get(f"{base}/recipes/article.brief")
    assert response.status_code == 200, response.text
    recipe = response.json()
    assert recipe["current_version"] == 1
    assert recipe["version"]["tool_allowlist"] == ["content.evidence_multi"]
    assert recipe["version"]["output_schema"]["properties"]["title_options"]["minItems"] == 8

async def test_write_article_brief_persists_brief_asset(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    source_ids: list[str] = []
    for body in ("签字不是技术判断，是责任转嫁。", "流程会稀释责任。"):
        created = await client.post(
            f"{base}/contents", json={"title": "简报来源", "body": body}
        )
        assert created.status_code == 201, created.text
        source_ids.append(created.json()["id"])

    queued = await client.post(
        f"{base}/article-briefs",
        json={
            "topic": "为什么签字权会变成责任转嫁",
            "objective": "解释问题",
            "audience": "带团队的技术负责人",
            "source_asset_ids": source_ids,
        },
    )
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]

    brief_payload = {
        "working_title": "签字权的真空",
        "goal": "解释签字为什么变成责任转嫁",
        "audience": "带团队的技术负责人",
        "audience_state": "他们见过签字，但没把签字当成责任设计问题。",
        "angle": "把签字从流程动作重新定义为责任分配。",
        "thesis": "签字不是技术判断，而是责任转嫁机制。",
        "keywords": ["签字", "责任", "流程"],
        "title_options": [f"标题 {index}" for index in range(1, 9)],
        "hook": "为什么每个团队都在签字，却没人真正负责？",
        "outline": [
            {
                "heading": "签字到底在确认什么",
                "purpose": "让读者看到签字不是技术动作。",
                "key_points": ["签字确认的是责任", "流程会稀释责任"],
                "evidence_refs": [0],
                "est_chars": 500,
            },
            {
                "heading": "责任如何被流程稀释",
                "purpose": "解释流程为什么让责任消失。",
                "key_points": ["集体决策", "责任扩散"],
                "evidence_refs": [1],
                "est_chars": 600,
            },
            {
                "heading": "怎么改",
                "purpose": "给读者一个可执行的方向。",
                "key_points": ["明确责任人", "记录判断依据"],
                "evidence_refs": [0, 1],
                "est_chars": 600,
            },
        ],
        "story_beats": ["场景", "冲突", "判断"],
        "style": "冷静、具体、以判断为主",
        "cta": "检查你们团队的签字流程。",
        "risks": ["不要把责任转嫁说成个人道德问题"],
        "evidence_gaps": ["缺少真实团队案例"],
    }

    async def fake_call_model(*args, **kwargs):
        return LlmResponse(
            text=json.dumps(brief_payload, ensure_ascii=False),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    patch_legacy_recipe_model(monkeypatch, fake_call_model)
    async with privileged_worker_session() as session:
        task = await session.get(Task, task_id)
    fn = get_handler("write_article_brief")
    assert fn is not None
    result = await fn(TaskContext.from_task(task))
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    asset = await client.get(f"{base}/assets/{result['content_id']}")
    assert asset.status_code == 200, asset.text
    payload = asset.json()
    assert payload["asset_type"] == "BRIEF"
    assert payload["title"] == "签字权的真空"
    assert payload["current_version"]["metadata"]["brief"]["thesis"] == brief_payload["thesis"]
    assert payload["current_version"]["metadata"]["source_asset_ids"] == source_ids

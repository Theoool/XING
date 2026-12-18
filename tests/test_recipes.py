"""S3.0 capability registry and Recipe runtime contracts."""

from __future__ import annotations

import json
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from xing.agents.provider import LlmResponse
from xing.core.dev_identity import ensure_dev_identity
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.models.capability import ToolCall
from xing.models.content import ContentVersion
from xing.models.knowledge import KnowledgeItem
from xing.models.runtime import AgentRun
from xing.models.task import Task
from xing.models.voice import CreatorVoice, CreatorVoiceVersion
from xing.recipes.runtime import (
    RecipeInputInvalid,
    RecipeOutputInvalid,
    ResolvedRecipe,
    _run_model_step,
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

    async with WorkerSession() as session:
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


async def test_variant_post_generates_child_and_can_detach(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    created = await client.post(
        f"{base}/contents",
        json={
            "title": "签字权的真空",
            "body": (
                "签字不是技术判断，是责任转嫁。"
                "团队把责任分散到流程里，谁都可以说这不是我的决定。"
            ),
        },
    )
    assert created.status_code == 201, created.text
    parent_id = created.json()["id"]

    async def fake_call_model(*args, **kwargs):
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "责任被流程稀释",
                    "body": "签字不是技术判断，是责任转嫁。",
                    "facts_used": [
                        {
                            "claim": "签字是责任转嫁",
                            "quote": "签字不是技术判断，是责任转嫁。",
                        }
                    ],
                    "self_check": {"within_length": True, "no_new_facts": True},
                    "platform_fields": {"cta": "你们团队谁在签字？"},
                },
                ensure_ascii=False,
            ),
            input_tokens=20,
            output_tokens=30,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)

    queued = await client.post(
        f"{base}/assets/{parent_id}/variants/generate",
        json={"recipe_key": "variant.post", "instruction": "压到 300 字以内"},
    )
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]

    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
    assert task is not None
    fn = get_handler("write_variant")
    assert fn is not None
    result = await fn(TaskContext.from_task(task))
    assert result["parent_asset_id"] == parent_id
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    children = await client.get(f"{base}/assets/{parent_id}/variants")
    assert children.status_code == 200, children.text
    child = children.json()[0]
    assert child["parent_asset_id"] == parent_id
    assert child["variant_group_id"] == parent_id

    group = await client.get(f"{base}/assets/{parent_id}/variant-group")
    assert group.status_code == 200, group.text
    assert group.json()["root"]["id"] == parent_id
    assert len(group.json()["members"]) == 1

    detached = await client.post(f"{base}/assets/{child['id']}/detach")
    assert detached.status_code == 200, detached.text
    assert detached.json()["variant_group_id"] is None
    assert detached.json()["detached_at"] is not None

    group_after = await client.get(f"{base}/assets/{parent_id}/variant-group")
    assert group_after.status_code == 200, group_after.text
    assert group_after.json()["members"] == []


async def test_variant_rejects_quote_not_in_source(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    created = await client.post(
        f"{base}/contents",
        json={"title": "母文", "body": "签字不是技术判断，是责任转嫁。"},
    )
    assert created.status_code == 201, created.text
    parent_id = created.json()["id"]
    queued = await client.post(
        f"{base}/assets/{parent_id}/variants/generate",
        json={"recipe_key": "variant.post"},
    )
    task_id = queued.json()["task_id"]

    async def fake_call_model(*args, **kwargs):
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "伪造引文",
                    "body": "这是一段伪造内容。",
                    "facts_used": [{"claim": "伪造", "quote": "原文没有这句话"}],
                    "self_check": {"within_length": True, "no_new_facts": True},
                    "platform_fields": {"cta": ""},
                },
                ensure_ascii=False,
            ),
            input_tokens=20,
            output_tokens=30,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
    fn = get_handler("write_variant")
    assert fn is not None
    with pytest.raises(ValueError, match="引文不能回指母文"):
        await fn(TaskContext.from_task(task))
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    children = await client.get(f"{base}/assets/{parent_id}/variants")
    assert children.status_code == 200, children.text
    assert children.json() == []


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
        definition={"stub_shape": {"body": "str"}},
    )


async def test_schema_violation_repairs_once(monkeypatch):
    calls: list[str] = []

    async def fake_call_model(*args, **kwargs):
        body = "x" * 20 if not calls else "short"
        calls.append(body)
        return LlmResponse(
            text=json.dumps({"body": body}),
            input_tokens=10,
            output_tokens=10,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    output = await _run_model_step(
        run_id=uuid4(),
        step_no=1,
        recipe=_schema_recipe(),
        step={},
        input_data={},
        previous=None,
    )
    assert output == {"body": "short"}
    assert len(calls) == 2


async def test_schema_violation_twice_is_terminal(monkeypatch):
    calls: list[str] = []

    async def fake_call_model(*args, **kwargs):
        calls.append("x" * 20)
        return LlmResponse(
            text=json.dumps({"body": "x" * 20}),
            input_tokens=10,
            output_tokens=10,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    with pytest.raises(RecipeOutputInvalid, match="符合 schema"):
        await _run_model_step(
            run_id=uuid4(),
            step_no=1,
            recipe=_schema_recipe(),
            step={},
            input_data={},
            previous=None,
        )
    assert len(calls) == 2


async def test_variant_formats_have_machine_contracts(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    expected = {
        "variant.post": ("POST", 4),
        "variant.note": ("NOTE", 2),
        "variant.script": ("SCRIPT", 2),
        "variant.summary": ("SUMMARY", 2),
    }
    for key, (_, version) in expected.items():
        response = await client.get(f"{base}/recipes/{key}")
        assert response.status_code == 200, response.text
        recipe = response.json()
        assert recipe["current_version"] == version
        contract = recipe["version"]
        assert set(contract["definition"]["stub_shape"]) == set(
            contract["output_schema"]["properties"]
        )
        assert "facts_used" in contract["output_schema"]["required"]
        # 提示词正文在代码里（xing.prompts.recipes），版本行只存指针。
        assert contract["prompt_fragments"] == {"builder": key}
        assert "voice" in contract["input_schema"]["properties"]

    post = (await client.get(f"{base}/recipes/variant.post")).json()
    assert post["version"]["output_schema"]["properties"]["body"]["maxLength"] == 320
    note = (await client.get(f"{base}/recipes/variant.note")).json()
    assert note["version"]["output_schema"]["properties"]["items"]["minItems"] == 3
    script = (await client.get(f"{base}/recipes/variant.script")).json()
    assert script["version"]["output_schema"]["properties"]["scenes"]["minItems"] == 4
    summary = (await client.get(f"{base}/recipes/variant.summary")).json()
    assert summary["version"]["output_schema"]["properties"]["body"]["maxLength"] == 220


async def test_note_recipe_runs_through_content_read(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    created = await client.post(
        f"{base}/contents",
        json={"title": "母文", "body": "签字不是技术判断，是责任转嫁。"},
    )
    assert created.status_code == 201, created.text
    parent_id = created.json()["id"]

    async def fake_call_model(*args, **kwargs):
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "三条笔记",
                    "body": "责任被流程稀释。",
                    "facts_used": [
                        {"claim": "责任转嫁", "quote": "签字不是技术判断，是责任转嫁。"}
                    ],
                    "self_check": {"within_length": True, "no_new_facts": True},
                    "platform_fields": {"cta": "你们团队谁签字？"},
                    "items": [
                        {"text": "签字是责任转嫁", "quote": "签字不是技术判断，是责任转嫁。"},
                        {"text": "流程会稀释责任", "quote": "签字不是技术判断，是责任转嫁。"},
                        {"text": "别把判断交给流程", "quote": "签字不是技术判断，是责任转嫁。"},
                    ],
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    result = await run_recipe(
        workspace_id=identity.workspace_id,
        recipe_key="variant.note",
        input_data={"source_asset_id": parent_id},
    )
    assert result.output["title"] == "三条笔记"
    assert len(result.output["items"]) == 3


async def test_variant_rejects_nested_quote_not_in_facts_used(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    created = await client.post(
        f"{base}/contents",
        json={"title": "母文", "body": "签字不是技术判断，是责任转嫁。"},
    )
    assert created.status_code == 201, created.text
    parent_id = created.json()["id"]
    queued = await client.post(
        f"{base}/assets/{parent_id}/variants/generate",
        json={"recipe_key": "variant.note", "asset_type": "NOTE"},
    )
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]

    async def fake_call_model(*args, **kwargs):
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "三条笔记",
                    "body": "责任被流程稀释。",
                    "facts_used": [
                        {"claim": "责任转嫁", "quote": "签字不是技术判断，是责任转嫁。"}
                    ],
                    "self_check": {"within_length": True, "no_new_facts": True},
                    "platform_fields": {"cta": "你们团队谁签字？"},
                    "items": [
                        {"text": "伪造", "quote": "知识库里没有这句"},
                        {"text": "伪造", "quote": "签字不是技术判断，是责任转嫁。"},
                        {"text": "伪造", "quote": "签字不是技术判断，是责任转嫁。"},
                    ],
                },
                ensure_ascii=False,
            ),
            input_tokens=20,
            output_tokens=30,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
    fn = get_handler("write_variant")
    assert fn is not None
    with pytest.raises(ValueError, match="不在 facts_used"):
        await fn(TaskContext.from_task(task))
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    children = await client.get(f"{base}/assets/{parent_id}/variants")
    assert children.status_code == 200, children.text
    assert children.json() == []


async def _seed_content_atoms(workspace_id, content_id, body: str) -> None:
    quotes = [
        "签字不是技术判断，是责任转嫁。",
        "流程会稀释责任。",
        "真正要改的是决策权。",
        "不要把判断交给流程。",
        "最后一句话也要有依据。",
    ]
    assert all(quote in body for quote in quotes)
    async with WorkerSession() as session:
        session.add_all(
            [
                KnowledgeItem(
                    workspace_id=workspace_id,
                    source_asset_id=content_id,
                    source_version_number=1,
                    kind="OPINION",
                    body=quote.rstrip("。"),
                    evidence_quote=quote,
                )
                for quote in quotes
            ]
        )
        await session.commit()


async def test_content_evidence_prefers_atoms_and_post_v3_uses_it(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    body = (
        "签字不是技术判断，是责任转嫁。流程会稀释责任。真正要改的是决策权。"
        "不要把判断交给流程。最后一句话也要有依据。"
    )
    created = await client.post(f"{base}/contents", json={"title": "证据母文", "body": body})
    assert created.status_code == 201, created.text
    content_id = created.json()["id"]
    await _seed_content_atoms(identity.workspace_id, content_id, body)

    captured: dict[str, str] = {}

    async def fake_call_model(*args, **kwargs):
        captured["prompt"] = kwargs["prompt"]
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "责任不是流程",
                    "body": "责任转嫁不是技术判断。",
                    "facts_used": [
                        {
                            "claim": "签字是责任转嫁",
                            "quote": "签字不是技术判断，是责任转嫁。",
                        }
                    ],
                    "self_check": {"within_length": True, "no_new_facts": True},
                    "platform_fields": {"cta": "你们团队谁签字？"},
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    result = await run_recipe(
        workspace_id=identity.workspace_id,
        recipe_key="variant.post",
        input_data={"source_asset_id": content_id},
    )
    assert result.output["title"] == "责任不是流程"
    assert '"evidence_mode": "ATOMS"' in captured["prompt"]
    assert '"atom_count": 5' in captured["prompt"]

    audit = await client.get(f"{base}/recipe-runs/{result.id}")
    assert audit.status_code == 200, audit.text
    tool_key = audit.json()["tool_calls"][0]["tool_key"]
    assert tool_key == "content.evidence"


async def test_content_evidence_falls_back_to_body(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    created = await client.post(
        f"{base}/contents",
        json={"title": "无原子母文", "body": "这是一段没有原子的正文。"},
    )
    assert created.status_code == 201, created.text
    content_id = created.json()["id"]
    captured: dict[str, str] = {}

    async def fake_call_model(*args, **kwargs):
        captured["prompt"] = kwargs["prompt"]
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "回退正文",
                    "body": "正文回退。",
                    "facts_used": [
                        {"claim": "正文存在", "quote": "这是一段没有原子的正文。"}
                    ],
                    "self_check": {"within_length": True, "no_new_facts": True},
                    "platform_fields": {"cta": ""},
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    result = await run_recipe(
        workspace_id=identity.workspace_id,
        recipe_key="variant.post",
        input_data={"source_asset_id": content_id},
    )
    assert result.output["title"] == "回退正文"
    assert '"evidence_mode": "BODY"' in captured["prompt"]
    assert "这是一段没有原子的正文。" in captured["prompt"]


async def test_variant_persists_fact_check_metadata(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    created = await client.post(
        f"{base}/contents",
        json={"title": "增长母文", "body": "增长30%。"},
    )
    assert created.status_code == 201, created.text
    parent_id = created.json()["id"]
    queued = await client.post(
        f"{base}/assets/{parent_id}/variants/generate",
        json={"recipe_key": "variant.post"},
    )
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]

    async def fake_call_model(*args, **kwargs):
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "增长变体",
                    "body": "增长50%。",
                    "facts_used": [{"claim": "增长", "quote": "增长30%。"}],
                    "self_check": {"within_length": True, "no_new_facts": True},
                    "platform_fields": {"cta": ""},
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
    fn = get_handler("write_variant")
    assert fn is not None
    result = await fn(TaskContext.from_task(task))
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    async with WorkerSession() as session:
        version = await session.scalar(
            select(ContentVersion)
            .where(ContentVersion.content_id == result["content_id"])
            .order_by(ContentVersion.version_number.desc())
            .limit(1)
        )
    assert version is not None
    fact_check = version.extra_metadata["fact_check"]
    assert fact_check["checked"] is True
    assert fact_check["passed"] is False
    assert fact_check["conflicts"][0]["source"] == "30%"
    assert fact_check["conflicts"][0]["variant"] == "50%"

    endpoint = await client.get(f"{base}/assets/{result['content_id']}/fact-check")
    assert endpoint.status_code == 200, endpoint.text
    assert endpoint.json()["fact_check"]["conflicts"][0]["variant"] == "50%"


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

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    async with WorkerSession() as session:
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


async def test_style_humanize_recipe_and_scan_tool_are_registered(client):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"

    response = await client.get(f"{base}/recipes/style.humanize")
    assert response.status_code == 200, response.text
    recipe = response.json()
    assert recipe["current_version"] == 3
    assert recipe["version"]["tool_allowlist"] == ["content.read", "style.slop_scan"]
    assert recipe["version"]["prompt_fragments"] == {"builder": "style.humanize"}

    tools = await client.get(f"{base}/tools")
    assert tools.status_code == 200, tools.text
    scan_tool = next(item for item in tools.json() if item["key"] == "style.slop_scan")
    assert scan_tool["version"]["handler_key"] == "xing.tools.style:slop_scan"


async def test_style_humanize_runs_after_content_read_and_scan(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    created = await client.post(
        f"{base}/contents",
        json={
            "title": "模板稿",
            "body": "值得注意的是，这套方案能够赋能团队并形成闭环。未来可期。",
        },
    )
    assert created.status_code == 201, created.text
    content_id = created.json()["id"]
    captured: dict[str, str] = {}

    async def fake_call_model(*args, **kwargs):
        captured["prompt"] = kwargs["prompt"]
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "模板稿",
                    "body": "这套方案让团队可以追踪每一步，也能看出问题卡在哪里。",
                    "plan": ["逐段提纲"],
                    "changed": True,
                    "changes": ["删除套话和抽象大词"],
                    "self_check": {
                        "facts_preserved": True,
                        "no_new_facts": True,
                        "naturalized": True,
                    },
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    result = await run_recipe(
        workspace_id=identity.workspace_id,
        recipe_key="style.humanize",
        input_data={"source_asset_id": content_id, "instruction": "保留原意"},
    )

    assert result.step_count == 3
    assert result.output["changed"] is True
    assert '"slop_scan"' in captured["prompt"]
    assert "值得注意的是" in captured["prompt"]
    assert "保留原意" in captured["prompt"]

    audit = await client.get(f"{base}/recipe-runs/{result.id}")
    assert audit.status_code == 200, audit.text
    assert [call["tool_key"] for call in audit.json()["tool_calls"]] == [
        "content.read",
        "style.slop_scan",
    ]


async def test_content_humanize_endpoint_persists_a_new_version(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    original = "2026年收入增长30%。值得注意的是，这件事非常重要。"
    created = await client.post(
        f"{base}/contents",
        json={"title": "收入变化", "body": original},
    )
    assert created.status_code == 201, created.text
    content_id = created.json()["id"]

    queued = await client.post(
        f"{base}/contents/{content_id}/humanize",
        json={"instruction": "保留所有数字"},
    )
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]

    async def fake_call_model(*args, **kwargs):
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "收入变化",
                    "body": "2026年收入增长30%。",
                    "plan": ["逐段提纲"],
                    "changed": True,
                    "changes": ["删除无信息量的总结句"],
                    "self_check": {
                        "facts_preserved": True,
                        "no_new_facts": True,
                        "naturalized": True,
                    },
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
    fn = get_handler("humanize_content")
    assert fn is not None
    result = await fn(TaskContext.from_task(task))
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    assert result["changed"] is True
    assert result["version_number"] == 2
    assert result["fact_check"]["checked"] is True
    assert result["fact_check"]["passed"] is True

    detail = await client.get(f"{base}/contents/{content_id}")
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["current_version_number"] == 2
    assert payload["current_version"]["body"] == "2026年收入增长30%。"
    # 租约失代重跑：同 task_id 再次执行必须复用已提交版本，不能制造 v3。
    again = await fn(TaskContext.from_task(task))
    assert again["reused"] is True
    assert again["version_number"] == 2
    detail_again = await client.get(f"{base}/contents/{content_id}")
    assert detail_again.json()["current_version_number"] == 2
    metadata = payload["current_version"]["metadata"]
    assert metadata["recipe_key"] == "style.humanize"
    assert metadata["agent"] == "style.humanize"
    assert metadata["changes"] == ["删除无信息量的总结句"]
    assert metadata["fact_check"]["passed"] is True

    async with WorkerSession() as session:
        old = await session.scalar(
            select(ContentVersion).where(
                ContentVersion.content_id == content_id,
                ContentVersion.version_number == 1,
            )
        )
    assert old is not None
    assert old.body == original


async def test_humanize_handler_passes_task_attempt_to_recipe_run(client, monkeypatch):
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    created = await client.post(
        f"{base}/contents",
        json={"title": "重试测试", "body": "2026年收入增长30%。值得注意的是，这很重要。"},
    )
    assert created.status_code == 201, created.text
    content_id = created.json()["id"]
    queued = await client.post(f"{base}/contents/{content_id}/humanize", json={})
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]

    async def fake_call_model(*args, **kwargs):
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "重试测试",
                    "body": "2026年收入增长30%。",
                    "plan": ["逐段提纲"],
                    "changed": True,
                    "changes": ["删除套话"],
                    "self_check": {
                        "facts_preserved": True,
                        "no_new_facts": True,
                        "naturalized": True,
                    },
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
        assert task is not None
        task.error = {"code": "PROVIDER_UNAVAILABLE", "grace_attempts": 1}
        await session.commit()
        task = await session.get(Task, task_id)
        assert task is not None
        context = TaskContext.from_task(task)
    assert context.attempt == 2

    fn = get_handler("humanize_content")
    assert fn is not None
    result = await fn(context)
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})
    assert result["changed"] is True

    async with WorkerSession() as session:
        runs = (
            await session.execute(
                select(AgentRun).where(AgentRun.task_id == task_id).order_by(AgentRun.started_at)
            )
        ).scalars().all()
    assert [run.attempt for run in runs] == [2]

async def test_humanize_handler_retries_when_scan_still_medium(client, monkeypatch):
    """第一轮几乎照抄原文（评分仍是 MEDIUM）时，带反馈再重写一轮并使用更好的一版。"""
    identity = await ensure_dev_identity()
    assert identity is not None
    base = f"/api/v1/workspaces/{identity.workspace_id}"
    original = (
        "在当今这个时代，值得注意的是，这套方案能赋能团队。"
        "首先，要立规矩。其次，要复盘。最后，要坚持。未来可期，让我们携手共进。"
    )
    created = await client.post(
        f"{base}/contents",
        json={"title": "模板稿", "body": original},
    )
    assert created.status_code == 201, created.text
    content_id = created.json()["id"]
    queued = await client.post(f"{base}/contents/{content_id}/humanize", json={})
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]

    calls = {"n": 0}

    async def fake_call_model(*args, **kwargs):
        calls["n"] += 1
        good = "团队每周五花十分钟对一遍这周的返工，把原因写在白板上。"
        body = original if calls["n"] == 1 else good
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "模板稿",
                    "body": body,
                    "plan": ["逐段提纲"],
                    "changed": True,
                    "changes": ["重写"],
                    "self_check": {
                        "facts_preserved": True,
                        "no_new_facts": True,
                        "naturalized": True,
                    },
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
    fn = get_handler("humanize_content")
    assert fn is not None
    result = await fn(TaskContext.from_task(task))
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    assert calls["n"] == 2
    assert result["attempts"] == 2
    assert result["slop_before"] >= 12
    assert result["slop_after"] < 12

    detail = await client.get(f"{base}/contents/{content_id}")
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["current_version_number"] == 2
    expected = "团队每周五花十分钟对一遍这周的返工，把原因写在白板上。"
    assert payload["current_version"]["body"] == expected
    metadata = payload["current_version"]["metadata"]
    assert metadata["humanize_attempts"] == 2
    assert metadata["slop_after"] < metadata["slop_before"]


def test_retry_instruction_keeps_within_schema_limit():
    from xing.recipes.humanize_handler import _retry_instruction

    long_instruction = "保留所有数字和引用。" * 120
    scanned = {"score": 19, "hits": [{"pattern": "机械对比或递进句式"}]}
    text = _retry_instruction(long_instruction, scanned)
    assert len(text) <= 1000
    assert "复查重写" in text
    assert text.startswith("保留所有数字")

    plain = _retry_instruction("", {"score": 19, "hits": []})
    assert len(plain) <= 1000
    assert "复查重写" in plain

async def _new_workspace(client) -> str:
    response = await client.post("/api/v1/workspaces", json={"name": f"recipe-voice-{uuid4()}"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _seed_voice(workspace_id: str, habit: str) -> None:
    """造一份最小可用的作者声音档案：一条习惯就够渲染出【你的表达习惯】。"""
    async with WorkerSession() as session:
        voice = CreatorVoice(
            workspace_id=UUID(workspace_id),
            kind="BODY",
            content_type="GENERAL",
            sample_count=10,
            current_version_number=1,
        )
        session.add(voice)
        await session.flush()
        session.add(
            CreatorVoiceVersion(
                workspace_id=UUID(workspace_id),
                voice_id=voice.id,
                version_number=1,
                fingerprint={"schema": "fp.v2", "sentence": {"mean": 22.0}},
                rules={"habits": [habit]},
                confidence=Decimal("0.80"),
                sample_count=10,
                derived_from={"samples": 10},
            )
        )
        await session.commit()


async def test_variant_handler_passes_author_voice_to_recipe(client, monkeypatch):
    """variant.* 现在读作者声音：INPUT.voice 进了提示词，模型按档案写而不是按模板写。"""
    workspace_id = await _new_workspace(client)
    base = f"/api/v1/workspaces/{workspace_id}"
    created = await client.post(
        f"{base}/contents",
        json={
            "title": "签字",
            "body": (
                "签字不是技术判断，是责任转嫁。团队把责任分散到流程里，"
                "谁都可以说这不是我的决定。"
            ),
        },
    )
    assert created.status_code == 201, created.text
    parent_id = created.json()["id"]
    await _seed_voice(workspace_id, "收尾常回到一个具体动作。")
    captured: dict[str, str] = {}

    async def fake_call_model(*args, **kwargs):
        captured["prompt"] = kwargs["prompt"]
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "五个签名，没人认账",
                    "body": "一张审批单上五个签名，出事时却没有一个人认账。",
                    "facts_used": [
                        {"claim": "签字是责任转嫁", "quote": "签字不是技术判断，是责任转嫁。"}
                    ],
                    "self_check": {"within_length": True, "no_new_facts": True},
                    "platform_fields": {"cta": ""},
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    queued = await client.post(
        f"{base}/assets/{parent_id}/variants/generate",
        json={"recipe_key": "variant.post"},
    )
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
    fn = get_handler("write_variant")
    assert fn is not None
    result = await fn(TaskContext.from_task(task))
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    assert result["content_id"]
    assert "【作者的声音】" in captured["prompt"]
    assert "收尾常回到一个具体动作" in captured["prompt"]


async def test_variant_handler_rejects_copy_of_source(client, monkeypatch):
    """整块照搬母文的短帖被拒收：引用能回指不等于不是缩写。"""
    workspace_id = await _new_workspace(client)
    base = f"/api/v1/workspaces/{workspace_id}"
    source = (
        "签字不是技术判断，是责任转嫁。团队把责任分散到流程里，"
        "谁都可以说这不是我的决定。真正要改的是决策权。"
    )
    created = await client.post(
        f"{base}/contents", json={"title": "签字", "body": source}
    )
    assert created.status_code == 201, created.text
    parent_id = created.json()["id"]
    queued = await client.post(
        f"{base}/assets/{parent_id}/variants/generate",
        json={"recipe_key": "variant.post"},
    )
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]

    async def fake_call_model(*args, **kwargs):
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "责任被稀释",
                    "body": (
                        "团队把责任分散到流程里，谁都可以说这不是我的决定。"
                        "真正要改的是决策权。"
                    ),
                    "facts_used": [
                        {"claim": "签字是责任转嫁", "quote": "签字不是技术判断，是责任转嫁。"}
                    ],
                    "self_check": {"within_length": True, "no_new_facts": True},
                    "platform_fields": {"cta": ""},
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
    fn = get_handler("write_variant")
    assert fn is not None
    with pytest.raises(ValueError, match="大面积复用母文"):
        await fn(TaskContext.from_task(task))
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})

    children = await client.get(f"{base}/assets/{parent_id}/variants")
    assert children.json() == []


async def test_style_humanize_receives_author_voice(client, monkeypatch):
    """style.humanize v3 把作者声音档案当主约束传进配方。"""
    workspace_id = await _new_workspace(client)
    base = f"/api/v1/workspaces/{workspace_id}"
    created = await client.post(
        f"{base}/contents",
        json={
            "title": "模板稿",
            "content_type": "ARTICLE",
            "body": "值得注意的是，这套方案能够赋能团队并形成闭环。未来可期。",
        },
    )
    assert created.status_code == 201, created.text
    content_id = created.json()["id"]
    await _seed_voice(workspace_id, "收尾常回到一个具体动作。")
    captured: dict[str, str] = {}

    async def fake_call_model(*args, **kwargs):
        captured["prompt"] = kwargs["prompt"]
        return LlmResponse(
            text=json.dumps(
                {
                    "title": "模板稿",
                    "body": "这套方案让团队能追踪每一步，也能看出问题卡在哪里。",
                    "plan": ["逐段提纲"],
                    "changed": True,
                    "changes": ["删除套话"],
                    "self_check": {
                        "facts_preserved": True,
                        "no_new_facts": True,
                        "naturalized": True,
                    },
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    # 走 handler（而不是 run_recipe）：读作者声音是 handler 的活儿。
    queued = await client.post(f"{base}/contents/{content_id}/humanize", json={})
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["task_id"]
    async with WorkerSession() as session:
        task = await session.get(Task, task_id)
    fn = get_handler("humanize_content")
    assert fn is not None
    result = await fn(TaskContext.from_task(task))
    await client.post(f"{base}/tasks/{task_id}/cancel", params={"reason": "test cleanup"})
    assert result["changed"] is True
    assert "收尾常回到一个具体动作" in captured["prompt"]

async def test_variant_rejects_homogeneous_sibling_structure(client, monkeypatch):
    """同组同类型变体结构太像 → 拒收；第一条变体的 metadata 记下 sibling_shape。"""
    workspace_id = await _new_workspace(client)
    base = f"/api/v1/workspaces/{workspace_id}"
    created = await client.post(
        f"{base}/contents",
        json={
            "title": "签字",
            "body": (
                "签字不是技术判断，是责任转嫁。团队把责任分散到流程里，"
                "谁都可以说这不是我的决定。"
            ),
        },
    )
    assert created.status_code == 201, created.text
    parent_id = created.json()["id"]

    bodies = [
        (
            "先说结论：流程越长，负责的人越少。\n\n"
            "中间这一段讲一个具体细节，把签字和拍板的关系说清楚。\n\n"
            "后来才明白，问题从来不在流程本身，而在没人愿意签字。"
        ),
        (
            "先说结论：审批越多，拍板的人越少。\n\n"
            "中间这一段讲另一个细节，把责任和权力的关系说清楚。\n\n"
            "后来才明白，问题从来不在审批本身，而在没人愿意负责。"
        ),
    ]
    titles = ["变体一", "变体二"]
    calls = {"n": 0}

    async def fake_call_model(*args, **kwargs):
        index = calls["n"]
        calls["n"] += 1
        return LlmResponse(
            text=json.dumps(
                {
                    "title": titles[index],
                    "body": bodies[index],
                    "facts_used": [
                        {"claim": "签字是责任转嫁", "quote": "签字不是技术判断，是责任转嫁。"}
                    ],
                    "self_check": {"within_length": True, "no_new_facts": True},
                    "platform_fields": {"cta": ""},
                },
                ensure_ascii=False,
            ),
            input_tokens=10,
            output_tokens=20,
            model="stub-1",
            request={},
            response={},
        )

    monkeypatch.setattr("xing.recipes.runtime.call_model", fake_call_model)
    fn = get_handler("write_variant")
    assert fn is not None

    first_q = await client.post(
        f"{base}/assets/{parent_id}/variants/generate", json={"recipe_key": "variant.post"}
    )
    assert first_q.status_code == 202, first_q.text
    first_tid = first_q.json()["task_id"]
    async with WorkerSession() as session:
        first_task = await session.get(Task, first_tid)
    first = await fn(TaskContext.from_task(first_task))
    await client.post(f"{base}/tasks/{first_tid}/cancel", params={"reason": "test cleanup"})

    async with WorkerSession() as session:
        first_version = await session.scalar(
            select(ContentVersion).where(ContentVersion.content_id == UUID(first["content_id"]))
        )
    assert first_version is not None
    sibling = first_version.extra_metadata["sibling_shape"]
    assert sibling["level"] == "OK"
    assert sibling["compared"] == 0

    second_q = await client.post(
        f"{base}/assets/{parent_id}/variants/generate", json={"recipe_key": "variant.post"}
    )
    assert second_q.status_code == 202, second_q.text
    second_tid = second_q.json()["task_id"]
    async with WorkerSession() as session:
        second_task = await session.get(Task, second_tid)
    with pytest.raises(ValueError, match="同组变体结构过于相似"):
        await fn(TaskContext.from_task(second_task))
    await client.post(f"{base}/tasks/{second_tid}/cancel", params={"reason": "test cleanup"})

    children = await client.get(f"{base}/assets/{parent_id}/variants")
    assert len(children.json()) == 1

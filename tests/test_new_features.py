"""Integration coverage for profile evidence, ACL, retry, analytics, variants."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.db.worker import privileged_worker_session
from xing.insights import handler as insight_handler
from xing.models.capability import Recipe, RecipeVersion, Tool, ToolVersion
from xing.models.task import Task
from xing.worker import queue, runner
from xing.worker.context import TaskContext

API = "/api/v1"


@pytest.fixture
async def temp_workspace(client):
    created = await client.post(f"{API}/workspaces", json={"name": f"feature-{uuid4()}"})
    assert created.status_code == 201, created.text
    workspace = created.json()
    yield workspace
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": workspace["id"]})
    await admin.dispose()


async def _content(client, workspace_id: str, title: str, body: str) -> str:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": title, "body": body},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _task(client, workspace_id: str, task_id: str) -> Task:
    async with privileged_worker_session() as session:
        task = await session.get(Task, UUID(task_id))
    assert task is not None
    return task


async def test_profile_evidence_and_opinion_analysis(client, temp_workspace, monkeypatch):
    workspace_id = temp_workspace["id"]
    body = "我长期关注 AI 工具和独立开发者。我更喜欢用具体案例解释判断。"
    content_id = await _content(client, workspace_id, "画像样本", body)
    profile_output = {
        "display_name": "测试作者",
        "headline": "关注 AI 工具的独立开发者",
        "bio": body,
        "domain": "AI 工具",
        "positioning": "用案例解释判断",
        "differentiation": "关注真实使用",
        "target_audience": "独立开发者",
        "audience_pain": "工具选择困难",
        "business_goal": None,
        "voice": {"tone": "克制"},
        "evidence": {
            "headline": [
                {"asset_id": content_id, "quote": "AI 工具和独立开发者", "note": "身份"}
            ]
            * 2,
            "bio": [{"asset_id": content_id, "quote": body, "note": "自述"}] * 2,
            "domain": [{"asset_id": content_id, "quote": "AI 工具", "note": "领域"}] * 2,
            "positioning": [
                {"asset_id": content_id, "quote": "具体案例", "note": "方法"}
            ] * 2,
            "differentiation": [],
            "target_audience": [],
            "audience_pain": [],
            "business_goal": [],
            "voice": [],
        },
    }

    async def fake_run_recipe(**kwargs):
        return SimpleNamespace(id=uuid4(), output=profile_output)

    async def fake_style(*args, **kwargs):
        return {
            "sample_count": 1,
            "confidence": 0.2,
            "metrics": {"avg_sentence_chars": 20},
            "top_terms": [{"term": "AI", "count": 2}],
            "traits": ["短句密集"],
        }

    monkeypatch.setattr(insight_handler, "run_recipe", fake_run_recipe)
    monkeypatch.setattr(insight_handler, "measure_style", fake_style)

    queued = await client.post(
        f"{API}/workspaces/{workspace_id}/ip-profiles/derive-evidence",
        json={"asset_ids": [content_id]},
    )
    assert queued.status_code == 202, queued.text
    task = await _task(client, workspace_id, queued.json()["task_id"])
    result = await insight_handler.derive_profile_evidence(TaskContext.from_task(task))
    assert result["evidence_gaps"]

    current = await client.get(f"{API}/workspaces/{workspace_id}/ip-profiles/current")
    assert current.status_code == 200, current.text
    profile = current.json()
    assert len(profile["evidence"]["headline"]) == 2
    assert "differentiation" in profile["evidence_gaps"]

    opinion_output = {
        "clusters": [
            {
                "cluster_key": "tooling",
                "label": "AI 工具选择",
                "summary": "从工具热度转向真实使用",
                "points": [
                    {
                        "asset_id": content_id,
                        "quote": "我长期关注 AI 工具和独立开发者。",
                        "statement": "关注工具和独立开发者",
                    },
                    {
                        "asset_id": content_id,
                        "quote": "我更喜欢用具体案例解释判断。",
                        "statement": "更重视具体案例",
                    },
                ],
            }
        ],
        "changes": [
            {
                "cluster_key": "tooling",
                "change_type": "REFINEMENT",
                "reason": "判断标准从关注工具变为具体案例",
                "before": {
                    "asset_id": content_id,
                    "quote": "我长期关注 AI 工具和独立开发者。",
                    "statement": "关注工具",
                },
                "after": {
                    "asset_id": content_id,
                    "quote": "我更喜欢用具体案例解释判断。",
                    "statement": "重视案例",
                },
            }
        ],
    }

    async def fake_opinion(**kwargs):
        return SimpleNamespace(id=None, output=opinion_output)

    monkeypatch.setattr(insight_handler, "run_recipe", fake_opinion)
    opinion = await client.post(
        f"{API}/workspaces/{workspace_id}/ip-profiles/opinion-analysis",
        json={"asset_ids": [content_id]},
    )
    assert opinion.status_code == 202, opinion.text
    opinion_task = await _task(client, workspace_id, opinion.json()["task_id"])
    await insight_handler.analyze_opinion_map(TaskContext.from_task(opinion_task))
    latest = await client.get(f"{API}/workspaces/{workspace_id}/ip-profiles/opinion-analysis")
    assert latest.status_code == 200, latest.text
    assert latest.json()["clusters"][0]["trend"] == "REFINEMENT"
    assert latest.json()["changes"][0]["change_type"] == "REFINEMENT"


async def test_acl_visibility_and_grants(client, auth_headers, temp_workspace):
    identity = await ensure_dev_identity()
    assert identity is not None
    workspace_id = temp_workspace["id"]
    content_id = await _content(client, workspace_id, "私有资产", "只有被授权的人能看。")
    set_private = await client.put(
        f"{API}/workspaces/{workspace_id}/assets/{content_id}/permissions",
        json={"visibility": "PRIVATE", "grants": []},
    )
    assert set_private.status_code == 200, set_private.text

    second_id = uuid4()
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text(
                "insert into users (id,email,display_name) values (:id,:email,'grantee')"
            ),
            {"id": second_id, "email": f"grantee-{second_id}@x.test"},
        )
        await conn.execute(
            text(
                "insert into workspace_members (workspace_id,user_id,role) "
                "values (:ws,:uid,'EDITOR')"
            ),
            {"ws": workspace_id, "uid": second_id},
        )
    await admin.dispose()
    headers = await auth_headers(second_id)

    hidden = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{content_id}", headers=headers
    )
    assert hidden.status_code == 404, hidden.text

    still_hidden = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{content_id}", headers=headers
    )
    assert still_hidden.status_code == 404, still_hidden.text

    shared = await client.put(
        f"{API}/workspaces/{workspace_id}/assets/{content_id}/permissions",
        json={
            "visibility": "SHARED",
            "grants": [
                {"subject_type": "USER", "user_id": str(second_id), "capability": "READ"}
            ],
        },
    )
    assert shared.status_code == 200, shared.text
    visible = await client.get(
        f"{API}/workspaces/{workspace_id}/assets/{content_id}", headers=headers
    )
    assert visible.status_code == 200, visible.text
    denied_write = await client.patch(
        f"{API}/workspaces/{workspace_id}/assets/{content_id}",
        json={"title": "越权改名"},
        headers=headers,
    )
    assert denied_write.status_code in {403, 404}, denied_write.text

    role_write = await client.put(
        f"{API}/workspaces/{workspace_id}/assets/{content_id}/permissions",
        json={
            "visibility": "SHARED",
            "grants": [
                {"subject_type": "ROLE", "role": "EDITOR", "capability": "WRITE"}
            ],
        },
    )
    assert role_write.status_code == 200, role_write.text
    allowed_write = await client.patch(
        f"{API}/workspaces/{workspace_id}/assets/{content_id}",
        json={"title": "授权改名"},
        headers=headers,
    )
    assert allowed_write.status_code == 200, allowed_write.text

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from users where id = :id"), {"id": second_id})
    await admin.dispose()


async def test_task_retry_resets_and_audits(client, temp_workspace):
    workspace_id = temp_workspace["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/tasks",
        json={"task_type": "echo", "input": {"fail_with": "boom"}},
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text("update tasks set max_retries = 0 where id = :id"), {"id": task_id}
        )
    await admin.dispose()
    outcome = await runner.claim_and_run(worker_id="retry-test", workspace_id=UUID(workspace_id))
    assert outcome is not None and outcome.status == "FAILED"

    retried = await client.post(f"{API}/workspaces/{workspace_id}/tasks/{task_id}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] in {"READY", "PENDING"}
    assert retried.json()["max_retries"] >= 1
    history = await client.get(f"{API}/workspaces/{workspace_id}/tasks/{task_id}/retries")
    assert history.status_code == 200, history.text
    assert len(history.json()) == 1

    running = await client.post(
        f"{API}/workspaces/{workspace_id}/tasks",
        json={"task_type": "echo", "input": {"sleep": 1}},
    )
    assert running.status_code == 201
    async with privileged_worker_session() as session:
        claimed = await queue.claim_one(
            session, worker_id="retry-test", workspace_id=UUID(workspace_id)
        )
        await session.commit()
    assert claimed is not None
    not_retryable = await client.post(
        f"{API}/workspaces/{workspace_id}/tasks/{claimed.id}/retry"
    )
    assert not_retryable.status_code == 409, not_retryable.text


async def test_analytics_and_variant_params(client, temp_workspace):
    workspace_id = temp_workspace["id"]
    quality = await client.get(f"{API}/workspaces/{workspace_id}/analytics/quality")
    assert quality.status_code == 200, quality.text
    assert {item["key"] for item in quality.json()["metrics"]} >= {
        "wago",
        "creative_adoption",
        "signal_groundedness",
    }
    cost = await client.get(f"{API}/workspaces/{workspace_id}/analytics/cost")
    assert cost.status_code == 200, cost.text
    assert cost.json()["currency"] == "USD"

    content_id = await _content(client, workspace_id, "变体参数", "一段用于测试变体参数的正文。")
    bad = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{content_id}/variants/generate",
        json={"recipe_key": "variant.post", "params": {"unknown": "x"}},
    )
    assert bad.status_code == 422, bad.text
    good = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{content_id}/variants/generate",
        json={"recipe_key": "variant.post", "params": {"instruction": "改短一点"}},
    )
    assert good.status_code == 202, good.text

async def test_insight_recipes_reference_registered_tools():
    """Recipe 的 allowlist 和 tool step 必须指向真实存在的 Tool。

    0046 曾把 ``content.evidence_many`` 写成 allowlist，而工具实际叫
    ``content.evidence_multi``。只 mock ``run_recipe`` 的测试抓不到这种错误，
    所以这里直接校验注册表。
    """
    async with privileged_worker_session() as session:
        rows = (
            await session.execute(
                select(
                    Recipe.key,
                    RecipeVersion.tool_allowlist,
                    RecipeVersion.definition,
                    RecipeVersion.input_schema,
                )
                .join(
                    RecipeVersion,
                    (RecipeVersion.recipe_id == Recipe.id)
                    & (RecipeVersion.version == Recipe.current_version),
                )
                .where(
                    Recipe.workspace_id.is_(None),
                    Recipe.key.in_(["ip.profile", "ip.opinion_map"]),
                )
            )
        ).all()
        assert {row[0] for row in rows} == {"ip.profile", "ip.opinion_map"}
        tool_schema = await session.scalar(
            select(ToolVersion.input_schema)
            .join(Tool, Tool.id == ToolVersion.tool_id)
            .where(
                Tool.key == "content.evidence_multi",
                ToolVersion.version == Tool.current_version,
            )
        )
        assert tool_schema is not None
        assert tool_schema["properties"]["asset_ids"]["maxItems"] == 20

        for key, allowlist, definition, input_schema in rows:
            assert input_schema["properties"]["asset_ids"]["maxItems"] == 20
            tools = set(
                (
                    await session.execute(
                        select(Tool.key).where(
                            Tool.key.in_(allowlist), Tool.status == "ACTIVE"
                        )
                    )
                ).scalars().all()
            )
            missing = set(allowlist) - tools
            assert not missing, f"{key} allowlist 指向不存在的 Tool: {missing}"
            step_tools = {
                step.get("tool")
                for step in definition.get("steps", [])
                if step.get("type") == "tool"
            }
            assert step_tools <= tools, f"{key} steps 指向不存在的 Tool: {step_tools - tools}"

async def test_profile_derivation_preserves_existing_identity_by_default(
    client, temp_workspace, monkeypatch
):
    workspace_id = temp_workspace["id"]
    content_id = await _content(
        client, workspace_id, "参考文章", "我长期关注 AI 工具。这只是我研究的一种写法。"
    )
    existing = await client.post(
        f"{API}/workspaces/{workspace_id}/ip-profiles",
        json={
            "display_name": "我的原创号",
            "positioning": "写自己的观察",
            "voice": {},
        },
    )
    assert existing.status_code == 201, existing.text

    async def fake_run_recipe(**kwargs):
        return SimpleNamespace(
            id=uuid4(),
            output={
                "display_name": "槽边往事",
                "headline": "模仿对象的名字不该覆盖我",
                "domain": "随笔",
                "positioning": "研究样本的定位",
                "voice": {"tone": "冷静"},
                "evidence": {},
            },
        )

    async def fake_style(*args, **kwargs):
        return {
            "sample_count": 1,
            "confidence": 0.2,
            "metrics": {},
            "top_terms": [],
            "traits": [],
        }

    monkeypatch.setattr(insight_handler, "run_recipe", fake_run_recipe)
    monkeypatch.setattr(insight_handler, "measure_style", fake_style)

    queued = await client.post(
        f"{API}/workspaces/{workspace_id}/ip-profiles/derive-evidence",
        json={"asset_ids": [content_id]},
    )
    assert queued.status_code == 202, queued.text
    task = await _task(client, workspace_id, queued.json()["task_id"])
    result = await insight_handler.derive_profile_evidence(TaskContext.from_task(task))
    assert result["identity_preserved"] is True
    assert result["derived_display_name"] == "槽边往事"

    current = (await client.get(f"{API}/workspaces/{workspace_id}/ip-profiles/current")).json()
    assert current["display_name"] == "我的原创号"
    assert current["positioning"] == "研究样本的定位"

    # 只有显式允许时才让资产反推改账号名。
    queued2 = await client.post(
        f"{API}/workspaces/{workspace_id}/ip-profiles/derive-evidence",
        json={"asset_ids": [content_id], "preserve_identity": False},
    )
    assert queued2.status_code == 202, queued2.text
    task2 = await _task(client, workspace_id, queued2.json()["task_id"])
    result2 = await insight_handler.derive_profile_evidence(TaskContext.from_task(task2))
    assert result2["identity_preserved"] is False
    renamed = (await client.get(f"{API}/workspaces/{workspace_id}/ip-profiles/current")).json()
    assert renamed["display_name"] == "槽边往事"


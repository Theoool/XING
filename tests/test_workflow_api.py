"""统一工作流交互：快照派生、选定动作、人工终审与 SSE。"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.models.decision import Decision, DecisionType
from xing.models.editorial import EditorialRun
from xing.models.task import Task, TaskStatus
from xing.models.topic import Topic, TopicStatus

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"workflow-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _activate_strategy(client: AsyncClient, workspace_id: str) -> None:
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/strategies",
        json={
            "name": "工作流测试战略",
            "strategy_config": {
                "positioning": "面向内容团队的 AI 观察",
                "content_directions": ["AI", "内容生产"],
                "target_audience": ["内容团队"],
            },
        },
    )
    assert created.status_code == 201, created.text
    activated = await client.post(
        f"{API}/workspaces/{workspace_id}/strategies/{created.json()['id']}/activate"
    )
    assert activated.status_code == 200, activated.text


async def _seed_discovery(
    workspace_id: UUID, seed_task_id: UUID
) -> tuple[UUID, UUID]:
    """把展开/检测/评分三环写成已成功，并造一个通过 + 一个被拒候选。"""
    async with privileged_worker_session() as session:
        seed = await session.get(Task, seed_task_id)
        assert seed is not None
        await session.execute(
            update(Task).where(Task.id == seed_task_id).values(status=TaskStatus.RUNNING)
        )
        await session.execute(
            update(Task)
            .where(Task.id == seed_task_id)
            .values(
                status=TaskStatus.SUCCEEDED,
                started_at=datetime.now(UTC),
                completed_at=datetime.now(UTC),
                output={"doc_count": 9, "stance_count": 6, "count": 2, "topic_ids": []},
            )
        )

        session.add(
            Task(
                workspace_id=workspace_id,
                task_type="check_opinion",
                status=TaskStatus.SUCCEEDED,
                dedup_key=f"{seed_task_id}:opinion",
                input={"seed_task_id": str(seed_task_id)},
                output={"checked": 2, "kept": 1, "rejected": [str(uuid4())]},
                completed_at=datetime.now(UTC),
            )
        )
        session.add(
            Task(
                workspace_id=workspace_id,
                task_type="score_topics",
                status=TaskStatus.SUCCEEDED,
                dedup_key=f"{seed_task_id}:score",
                input={"seed_task_id": str(seed_task_id)},
                output={"scored": 1, "recommended": []},
                completed_at=datetime.now(UTC),
            )
        )

        good = Topic(
            workspace_id=workspace_id,
            seed_task_id=seed_task_id,
            title="好选题：AI 采用率低缺的是可撤销性",
            status=TopicStatus.RECOMMENDED,
            trend_score=0.7,
            relevance_score=0.8,
            potential_score=0.75,
            brief={
                "stage": "EXPANDED",
                "angle": "从信任成本切入",
                "audience": "合规负责人",
                "thesis": "缺的不是准确率，而是可撤销性。",
                "why_now": "监管开始要求可追溯。",
                "stances": [{"label": "反方"}, {"label": "正方"}, {"label": "亲历者"}],
                "opinion": {"checked": True, "verdict": "GROUNDED", "reason": "真实分歧"},
            },
        )
        bad = Topic(
            workspace_id=workspace_id,
            seed_task_id=seed_task_id,
            title="坏选题：没有真实舆论",
            status=TopicStatus.REJECTED,
            brief={
                "stage": "EXPANDED",
                "opinion": {"checked": True, "verdict": "UNGROUNDED", "reason": "没有持有者"},
            },
        )
        session.add_all([good, bad])
        await session.commit()
        await session.refresh(good)
        await session.refresh(bad)
        return good.id, bad.id


async def test_create_discovery_with_event_seed_serializes_uuid(
    client: AsyncClient, workspace: dict
) -> None:
    """event 种子含 UUID，写入任务 JSONB input 前必须转成字符串。"""
    await _activate_strategy(client, workspace["id"])
    event_id = uuid4()

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows",
        json={"seed_type": "event", "event_id": str(event_id)},
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["workflow_id"]
    seed_task_id = UUID(workflow_id.removeprefix("seed_"))

    async with privileged_worker_session() as session:
        task = await session.get(Task, seed_task_id)
        assert task is not None
        assert task.input["seed_type"] == "event"
        assert task.input["event_id"] == str(event_id)


async def test_discovery_snapshot_and_select_action_is_idempotent(
    client: AsyncClient, workspace: dict
) -> None:
    ws = UUID(workspace["id"])
    await _activate_strategy(client, workspace["id"])

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows",
        json={"seed_type": "direction", "direction": "AI 审批该如何落地"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    workflow_id = body["workflow_id"]
    assert workflow_id.startswith("seed_")
    assert body["snapshot"]["kind"] == "DISCOVERY"
    assert [step["key"] for step in body["snapshot"]["steps"]] == [
        "expand",
        "opinion",
        "score",
        "select",
    ]
    seed_task_id = UUID(workflow_id.removeprefix("seed_"))

    good_id, bad_id = await _seed_discovery(ws, seed_task_id)

    snapshot = await client.get(f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}")
    assert snapshot.status_code == 200, snapshot.text
    snap = snapshot.json()
    assert snap["status"] == "WAITING_HUMAN"
    assert snap["gate"]["type"] == "TOPIC_SELECTION"
    by_id = {row["id"]: row for row in snap["artifacts"]["candidates"]}
    assert by_id[str(good_id)]["can_select"] is True
    assert by_id[str(bad_id)]["can_select"] is False
    assert by_id[str(bad_id)]["blocked_reason"] == "TOPIC_NOT_SELECTABLE"

    selected = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}/actions",
        json={"action": "select_topic", "topic_id": str(good_id), "rationale": "符合定位"},
    )
    assert selected.status_code == 200, selected.text
    selected_body = selected.json()
    assert selected_body["redirect_workflow_id"].startswith("work_")
    assert selected_body["snapshot"]["kind"] == "PRODUCTION"
    run_id = UUID(selected_body["redirect_workflow_id"].removeprefix("work_"))
    step_keys = [step["key"] for step in selected_body["snapshot"]["steps"]]
    assert step_keys[0:4] == ["expand", "opinion", "score", "select"]
    assert "research" in step_keys
    assert step_keys[-2:] == ["review", "human"]

    repeated = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}/actions",
        json={"action": "select_topic", "topic_id": str(good_id)},
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["redirect_workflow_id"] == f"work_{run_id}"

    async with privileged_worker_session() as session:
        runs = await session.scalar(
            select(func.count()).select_from(EditorialRun).where(EditorialRun.topic_id == good_id)
        )
        decisions = await session.scalar(
            select(func.count())
            .select_from(Decision)
            .where(
                Decision.topic_id == good_id,
                Decision.decision_type == DecisionType.TOPIC_SELECTION,
            )
        )
        deepen_tasks = await session.scalar(
            select(func.count())
            .select_from(Task)
            .where(
                Task.workspace_id == ws,
                Task.task_type == "deepen_topic",
                Task.dedup_key == f"run:{run_id}:research:0",
            )
        )
    assert runs == 1
    assert decisions == 1
    assert deepen_tasks == 1

    detail = await client.get(
        f"{API}/workspaces/{workspace['id']}/workflows/{selected_body['redirect_workflow_id']}/steps/research"
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["step"]["key"] == "research"

    # 选定后的发现工作流是终态：SSE 应发 snapshot 后立即 done 并关闭。
    events = await client.get(f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}/events")
    assert events.status_code == 200, events.text
    assert "event: snapshot" in events.text
    assert "event: done" in events.text


async def _content_run_ready_for_human(
    client: AsyncClient, workspace_id: str
) -> tuple[str, str]:
    content = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={
            "title": "终审测试稿",
            "body": "这是一篇用于工作流终审测试的稿件。" * 10,
            "content_type": "ARTICLE",
        },
    )
    assert content.status_code == 201, content.text
    content_id = content.json()["id"]
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/editorial/runs",
        json={"content_id": content_id},
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["run"]["id"]

    async with privileged_worker_session() as session:
        run = await session.get(EditorialRun, UUID(run_id))
        assert run is not None
        tasks = list(
            (
                await session.execute(
                    select(Task).where(
                        Task.workspace_id == UUID(workspace_id),
                        Task.task_type == "review_content",
                    )
                )
            )
            .scalars()
            .all()
        )
        for task in tasks:
            if str((task.input or {}).get("editorial_run_id")) != run_id:
                continue
            await session.execute(
                update(Task).where(Task.id == task.id).values(status=TaskStatus.RUNNING)
            )
            await session.execute(
                update(Task)
                .where(Task.id == task.id)
                .values(
                    status=TaskStatus.SUCCEEDED,
                    completed_at=datetime.now(UTC),
                    output={"verdict": "PASS", "score": 90, "issues": []},
                )
            )
        run.stage = "human"
        run.status = "WAITING_HUMAN"
        await session.commit()
    return content_id, run_id


async def test_human_gate_approve_and_request_revision(
    client: AsyncClient, workspace: dict
) -> None:
    _content_id, run_id = await _content_run_ready_for_human(client, workspace["id"])
    workflow_id = f"work_{run_id}"

    snapshot = await client.get(f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}")
    assert snapshot.status_code == 200, snapshot.text
    snap = snapshot.json()
    assert snap["status"] == "WAITING_HUMAN"
    assert snap["gate"]["type"] == "HUMAN_REVIEW"
    assert [step["key"] for step in snap["steps"]] == ["review", "human"]

    missing_comment = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}/actions",
        json={"action": "request_revision", "comment": "   "},
    )
    assert missing_comment.status_code == 422, missing_comment.text

    approved = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}/actions",
        json={"action": "approve", "comment": "可以发布"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["snapshot"]["status"] == "DONE"


async def test_request_revision_enqueues_one_rewrite(
    client: AsyncClient, workspace: dict
) -> None:
    _content_id, run_id = await _content_run_ready_for_human(client, workspace["id"])
    workflow_id = f"work_{run_id}"

    revised = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}/actions",
        json={"action": "request_revision", "comment": "请把结论放到开头，并补充反例回应"},
    )
    assert revised.status_code == 200, revised.text
    snap = revised.json()["snapshot"]
    assert snap["status"] == "RUNNING"
    assert snap["phase"] == "revise"

    async with privileged_worker_session() as session:
        rewrites = list(
            (
                await session.execute(
                    select(Task).where(
                        Task.workspace_id == UUID(workspace["id"]),
                        Task.task_type == "rewrite_content",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(rewrites) == 1
    assert "请把结论放到开头" in rewrites[0].input["instruction"]

async def test_role_filter_hides_approve_from_editor(
    client: AsyncClient, workspace: dict
) -> None:
    _content_id, run_id = await _content_run_ready_for_human(client, workspace["id"])
    _content_id2, run_id2 = await _content_run_ready_for_human(client, workspace["id"])
    from xing.db.session import SessionLocal, bind_rls
    from xing.services import workflow_service

    async with SessionLocal() as session:
        await bind_rls(
            session,
            user_id=UUID(workspace["created_by"]),
            workspace_id=UUID(workspace["id"]),
        )
        editor = await workflow_service.get_snapshot(
            session,
            workspace_id=UUID(workspace["id"]),
            workflow_ref=f"work_{run_id}",
            role="EDITOR",
        )
        admin = await workflow_service.get_snapshot(
            session,
            workspace_id=UUID(workspace["id"]),
            workflow_ref=f"work_{run_id2}",
            role="ADMIN",
        )
    assert editor.gate is not None
    assert all(action.id != "approve" for action in editor.gate.actions)
    assert any(action.id == "cancel" for action in editor.gate.actions)
    assert admin.gate is not None
    assert any(action.id == "approve" for action in admin.gate.actions)


async def test_failed_discovery_step_can_retry(
    client: AsyncClient, workspace: dict
) -> None:
    await _activate_strategy(client, workspace["id"])
    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows",
        json={"seed_type": "direction", "direction": "失败后重试"},
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["workflow_id"]
    seed_id = UUID(workflow_id.removeprefix("seed_"))

    async with privileged_worker_session() as session:
        await session.execute(
            update(Task).where(Task.id == seed_id).values(status=TaskStatus.RUNNING)
        )
        await session.execute(
            update(Task)
            .where(Task.id == seed_id)
            .values(status=TaskStatus.FAILED, error={"code": "NO_SEARCH", "message": "搜索失败"})
        )
        await session.commit()

    failed = await client.get(f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}")
    assert failed.status_code == 200, failed.text
    body = failed.json()
    assert body["status"] == "FAILED"
    assert body["gate"]["type"] == "ATTENTION_REQUIRED"
    assert any(action["id"] == "retry_stage" for action in body["gate"]["actions"])

    retried = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}/actions",
        json={"action": "retry_stage"},
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["snapshot"]["status"] == "RUNNING"


async def test_cancel_and_restart_workflow(
    client: AsyncClient, workspace: dict
) -> None:
    _content_id, run_id = await _content_run_ready_for_human(client, workspace["id"])
    workflow_id = f"work_{run_id}"

    cancelled = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}/actions",
        json={"action": "cancel", "reason": "先停一下"},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["snapshot"]["status"] == "CANCELLED"
    assert any(
        action["id"] == "restart" for action in cancelled.json()["snapshot"]["allowed_actions"]
    )

    restarted = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}/actions",
        json={"action": "restart"},
    )
    assert restarted.status_code == 200, restarted.text
    assert restarted.json()["redirect_workflow_id"].startswith("work_")
    assert restarted.json()["redirect_workflow_id"] != workflow_id


async def test_select_topic_passes_content_type_to_run(
    client: AsyncClient, workspace: dict
) -> None:
    """工作流动作里的 content_type 必须落到新建的 editorial run 上（否则永远按 ARTICLE 写）。"""
    ws = UUID(workspace["id"])
    await _activate_strategy(client, workspace["id"])

    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows",
        json={"seed_type": "direction", "direction": "AI 审批该如何落地"},
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["workflow_id"]
    seed_task_id = UUID(workflow_id.removeprefix("seed_"))
    good_id, _bad = await _seed_discovery(ws, seed_task_id)

    selected = await client.post(
        f"{API}/workspaces/{workspace['id']}/workflows/{workflow_id}/actions",
        json={
            "action": "select_topic",
            "topic_id": str(good_id),
            "content_type": "VIDEO_SCRIPT",
        },
    )
    assert selected.status_code == 200, selected.text
    run_id = UUID(selected.json()["redirect_workflow_id"].removeprefix("work_"))
    async with privileged_worker_session() as session:
        run = await session.get(EditorialRun, run_id)
        assert run is not None
        assert (run.state or {}).get("content_type") == "VIDEO_SCRIPT"
